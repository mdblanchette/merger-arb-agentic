"""The read-only tools an agent can use to look things up about one deal."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from pydantic import TypeAdapter, ValidationError

from mergerarb.schemas import (
    DealCard,
    DocumentRef,
    DocumentSection,
    NoArguments,
    PriceHistory,
    PricePoint,
    ReadSectionArguments,
)
from mergerarb.store import NotAvailable, SnapshotStore

SECTION_CHARS = 4_000
PRICE_FORM = "PRICES"
"""Form type of price files, which are stored as documents like any filing."""

_REFS = TypeAdapter(tuple[DocumentRef, ...])
_PRICES = TypeAdapter(tuple[PricePoint, ...])


def split_sections(text: str, limit: int = SECTION_CHARS) -> list[str]:
    """Group whole paragraphs into sections of at most limit characters.

    A single paragraph longer than the limit is cut.
    """
    sections: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        for start in range(0, len(paragraph), limit):
            piece = paragraph[start : start + limit]
            joined = f"{current}\n\n{piece}" if current else piece
            if len(joined) <= limit:
                current = joined
            else:
                sections.append(current)
                current = piece
    return [*sections, current]


class DealTools:
    """Lookups for one deal at one moment.

    The harness fixes both when it creates this object. No tool accepts a deal or
    a date, so a model cannot ask about another one.
    """

    def __init__(self, store: SnapshotStore, deal_id: str, as_of: datetime) -> None:
        self._store = store
        self._deal_id = deal_id
        self._as_of = as_of
        self._opened: list[str] = []

    @property
    def documents_opened(self) -> tuple[str, ...]:
        """Documents whose contents were returned, in the order first opened."""
        return tuple(self._opened)

    def get_deal_card(self) -> DealCard:
        return self._store.deal_card(self._deal_id, self._as_of)

    def list_documents(self) -> tuple[DocumentRef, ...]:
        return self._store.documents(self._deal_id, self._as_of)

    def read_section(self, doc_id: str, section: int = 1) -> DocumentSection:
        sections = split_sections(self._store.read_document(self._deal_id, doc_id, self._as_of))
        if not 1 <= section <= len(sections):
            raise NotAvailable(f"section {section} does not exist, the last is {len(sections)}")
        self._mark_opened(doc_id)
        return DocumentSection(
            doc_id=doc_id,
            section=section,
            total_sections=len(sections),
            text=sections[section - 1],
        )

    def get_prices(self) -> PriceHistory:
        files = [ref for ref in self.list_documents() if ref.form_type == PRICE_FORM]
        if not files:
            raise NotAvailable(f"no prices for {self._deal_id}")
        doc_id = files[-1].doc_id
        text = self._store.read_document(self._deal_id, doc_id, self._as_of)
        self._mark_opened(doc_id)
        return PriceHistory(doc_id=doc_id, prices=_PRICES.validate_json(text))

    def call(self, name: str, arguments: Mapping[str, object]) -> str:
        """Run a tool a model asked for. Its mistakes come back as text, so it can retry."""
        try:
            if name == "read_section":
                wanted = ReadSectionArguments.model_validate(arguments)
                return self.read_section(wanted.doc_id, wanted.section).model_dump_json()
            NoArguments.model_validate(arguments)
            match name:
                case "get_deal_card":
                    return self.get_deal_card().model_dump_json()
                case "list_documents":
                    return _REFS.dump_json(self.list_documents()).decode()
                case "get_prices":
                    return self.get_prices().model_dump_json()
                case _:
                    return f"error: there is no tool called {name!r}"
        except (NotAvailable, ValidationError) as error:
            return f"error: {error}"

    def _mark_opened(self, doc_id: str) -> None:
        if doc_id not in self._opened:
            self._opened.append(doc_id)
