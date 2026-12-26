"""Point-in-time storage for documents, deal cards and run records.

Everything lives in one SQLite file. Rows are only ever added: triggers in the
database refuse updates and deletes, so a replay finds exactly what was there.

The store holds both sides of every comparison between records, so those checks
run here, when a record is saved.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from types import TracebackType
from typing import Self

from mergerarb.schemas import CheckRecord, DealCard, DocumentRef, ForecastRecord

_TABLES = """
CREATE TABLE IF NOT EXISTS documents (
    deal_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (deal_id, doc_id)
);
CREATE TABLE IF NOT EXISTS deal_cards (
    deal_id TEXT NOT NULL,
    as_of TEXT NOT NULL,
    card TEXT NOT NULL,
    PRIMARY KEY (deal_id, as_of)
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT NOT NULL PRIMARY KEY,
    kind TEXT NOT NULL,
    record TEXT NOT NULL
);
"""

_IMMUTABLE = """
CREATE TRIGGER IF NOT EXISTS {table}_no_{action} BEFORE {action} ON {table}
BEGIN SELECT RAISE(ABORT, 'stored records are immutable'); END;
"""


class NotAvailable(LookupError):
    """Nothing matching was known at the requested time."""


class RejectedRecord(ValueError):
    """The record contradicts something already in the store."""


def content_id(text: str) -> str:
    """The document ID for this exact text."""
    return "sha256:" + sha256(text.encode()).hexdigest()


def contains_quote(text: str, quote: str) -> bool:
    """Whether the quote appears word for word, ignoring line breaks and extra spaces.

    It must start and end on whole words and numbers. Otherwise "committed" would
    match inside "uncommitted", and "$45" inside "$45.10".
    """
    words = re.escape(" ".join(quote.split()))
    pattern = rf"(?<!\w)(?<!\d[.,]){words}(?!\w)(?![.,]\d)"
    return re.search(pattern, " ".join(text.split())) is not None


class SnapshotStore:
    def __init__(self, path: Path | str = ":memory:") -> None:
        self._db = sqlite3.connect(path)
        self._db.executescript(_TABLES)
        for table in ("documents", "deal_cards", "runs"):
            for action in ("UPDATE", "DELETE"):
                self._db.executescript(_IMMUTABLE.format(table=table, action=action))

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._db.close()

    # --- Documents ------------------------------------------------------------------

    def add_document(
        self,
        deal_id: str,
        text: str,
        *,
        form_type: str,
        source_url: str,
        filed_at: datetime,
        received_at: datetime,
        accession_number: str | None = None,
    ) -> DocumentRef:
        """Save a document. Saving the same text again keeps the first record."""
        if not text.strip():
            raise ValueError("a document cannot be blank")
        ref = DocumentRef(
            doc_id=content_id(text),
            form_type=form_type,
            accession_number=accession_number,
            source_url=source_url,
            filed_at=filed_at,
            received_at=received_at,
        )
        with self._db:
            self._db.execute(
                "INSERT INTO documents VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (deal_id, ref.doc_id, ref.model_dump_json(), text),
            )
        row = self._db.execute(
            "SELECT ref FROM documents WHERE deal_id = ? AND doc_id = ?", (deal_id, ref.doc_id)
        ).fetchone()
        return DocumentRef.model_validate_json(row[0])

    def documents(self, deal_id: str, as_of: datetime) -> tuple[DocumentRef, ...]:
        """Documents received by as_of, oldest first."""
        rows = self._db.execute("SELECT ref FROM documents WHERE deal_id = ?", (deal_id,))
        refs = [DocumentRef.model_validate_json(row[0]) for row in rows]
        return tuple(sorted((r for r in refs if r.visible_at(as_of)), key=lambda r: r.received_at))

    def read_document(self, deal_id: str, doc_id: str, as_of: datetime) -> str:
        """The full text. A document from the future looks the same as a missing one."""
        row = self._db.execute(
            "SELECT ref, text FROM documents WHERE deal_id = ? AND doc_id = ?", (deal_id, doc_id)
        ).fetchone()
        if row is None or not DocumentRef.model_validate_json(row[0]).visible_at(as_of):
            raise NotAvailable(f"no document {doc_id} for {deal_id}")
        return str(row[1])

    # --- Deal cards -----------------------------------------------------------------

    def add_deal_card(self, card: DealCard) -> None:
        """Save a card, if every source it cites had been received by the card's date."""
        for doc_id in card.sources:
            try:
                self.read_document(card.deal_id, doc_id, card.as_of)
            except NotAvailable as error:
                raise RejectedRecord(f"deal card source: {error}") from error
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO deal_cards VALUES (?, ?, ?)",
                    (card.deal_id, card.as_of.astimezone(UTC).isoformat(), card.model_dump_json()),
                )
        except sqlite3.IntegrityError as error:
            raise RejectedRecord(f"{card.deal_id} already has a card at {card.as_of}") from error

    def deal_card(self, deal_id: str, as_of: datetime) -> DealCard:
        """The latest card dated at or before as_of."""
        rows = self._db.execute("SELECT card FROM deal_cards WHERE deal_id = ?", (deal_id,))
        cards = [DealCard.model_validate_json(row[0]) for row in rows]
        known = [card for card in cards if card.as_of <= as_of]
        if not known:
            raise NotAvailable(f"no deal card for {deal_id}")
        return max(known, key=lambda card: card.as_of)

    # --- Run records ----------------------------------------------------------------

    def save_forecast(self, record: ForecastRecord) -> None:
        texts = self._texts_seen(record)
        for claim in record.output.claims:
            if not contains_quote(texts[claim.doc_id], claim.quote):
                raise RejectedRecord(f"claim {claim.claim_id}: quote is not in the document")
        self._save_run("forecast", record)

    def save_check(self, record: CheckRecord) -> None:
        try:
            forecast = self.forecast(record.forecast_run_id)
        except NotAvailable as error:
            raise RejectedRecord(str(error)) from error
        for field in ("deal_id", "as_of", "condition"):
            if getattr(record, field) != getattr(forecast, field):
                raise RejectedRecord(f"check and forecast have a different {field}")
        unknown = set(record.claims_selected) - {c.claim_id for c in forecast.output.claims}
        if unknown:
            raise RejectedRecord(f"the forecast never made these claims: {sorted(unknown)}")
        texts = self._texts_seen(record)
        for item in record.output.items:
            if item.evidence_doc_id is None or item.evidence_quote is None:
                continue
            if not contains_quote(texts[item.evidence_doc_id], item.evidence_quote):
                raise RejectedRecord(f"verdict on {item.claim_id}: quote is not in the document")
        self._save_run("check", record)

    def forecast(self, run_id: str) -> ForecastRecord:
        return ForecastRecord.model_validate_json(self._load_run("forecast", run_id))

    def check(self, run_id: str) -> CheckRecord:
        return CheckRecord.model_validate_json(self._load_run("check", run_id))

    def _texts_seen(self, record: ForecastRecord | CheckRecord) -> dict[str, str]:
        """Text of every document the run opened, if all were visible to it."""
        try:
            return {
                doc_id: self.read_document(record.deal_id, doc_id, record.as_of)
                for doc_id in record.documents_seen
            }
        except NotAvailable as error:
            raise RejectedRecord(f"run {record.run_id}: {error} at {record.as_of}") from error

    def _save_run(self, kind: str, record: ForecastRecord | CheckRecord) -> None:
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO runs VALUES (?, ?, ?)",
                    (record.run_id, kind, record.model_dump_json()),
                )
        except sqlite3.IntegrityError as error:
            raise RejectedRecord(f"run {record.run_id} is already saved") from error

    def _load_run(self, kind: str, run_id: str) -> str:
        row = self._db.execute(
            "SELECT record FROM runs WHERE kind = ? AND run_id = ?", (kind, run_id)
        ).fetchone()
        if row is None:
            raise NotAvailable(f"no {kind} with run ID {run_id}")
        return str(row[0])
