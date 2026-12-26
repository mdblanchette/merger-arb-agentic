from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from mergerarb.schemas import CheckRecord, DealCard, DocumentRef, ForecastRecord
from mergerarb.store import (
    NotAvailable,
    RejectedRecord,
    SnapshotStore,
    contains_quote,
    content_id,
)
from tests import factories as f

DEAL = "acme-globex-2026"
AGREEMENT = f"The merger agreement.\n\n{f.QUOTE}"
MINUTE = timedelta(minutes=1)


@pytest.fixture
def store() -> Iterator[SnapshotStore]:
    with SnapshotStore() as empty:
        yield empty


def add(store: SnapshotStore, text: str = AGREEMENT, received: datetime = f.FILED_AT) -> str:
    ref = store.add_document(
        DEAL,
        text,
        form_type="8-K",
        source_url="https://example.com/filing",
        filed_at=f.FILED_AT,
        received_at=received,
    )
    return ref.doc_id


def card(doc_id: str, **overrides: Any) -> DealCard:
    return DealCard.model_validate(f.deal_card(sources=[doc_id], **overrides))


def forecast(doc_id: str, quote: str = f.QUOTE, **overrides: Any) -> ForecastRecord:
    claim = f.claim("c1") | {"doc_id": doc_id, "quote": quote}
    payload = f.forecast_record(output=f.forecast_output(claims=[claim]), documents_seen=[doc_id])
    return ForecastRecord.model_validate(payload | overrides)


def check(doc_id: str, claim_id: str = "c1", quote: str = f.QUOTE, **overrides: Any) -> CheckRecord:
    item = f.check_item(claim_id) | {"evidence_doc_id": doc_id, "evidence_quote": quote}
    payload = f.check_record(
        claims_selected=[claim_id], output={"items": [item]}, documents_seen=[doc_id]
    )
    return CheckRecord.model_validate(payload | overrides)


# --- Documents ------------------------------------------------------------------------


def test_document_appears_only_once_received(store: SnapshotStore) -> None:
    received = f.FILED_AT + timedelta(hours=2)
    doc_id = add(store, received=received)
    before = received - MINUTE
    assert store.documents(DEAL, before) == ()
    assert [ref.doc_id for ref in store.documents(DEAL, received)] == [doc_id]
    assert store.read_document(DEAL, doc_id, received) == AGREEMENT
    with pytest.raises(NotAvailable):
        store.read_document(DEAL, doc_id, before)


def test_future_and_missing_documents_give_the_same_error(store: SnapshotStore) -> None:
    """Otherwise the message would reveal that something is coming."""
    future = add(store, received=f.AS_OF + MINUTE)
    missing = content_id("never saved")
    messages = []
    for doc_id in (future, missing):
        with pytest.raises(NotAvailable) as caught:
            store.read_document(DEAL, doc_id, f.AS_OF)
        messages.append(str(caught.value).replace(doc_id, "ID"))
    assert messages[0] == messages[1]


def test_documents_are_listed_oldest_first_and_per_deal(store: SnapshotStore) -> None:
    second = add(store, "second", received=f.FILED_AT + MINUTE)
    first = add(store, "first")
    assert [ref.doc_id for ref in store.documents(DEAL, f.AS_OF)] == [first, second]
    assert store.documents("another-deal", f.AS_OF) == ()


def test_one_changed_character_gives_a_new_document(store: SnapshotStore) -> None:
    assert add(store, "The price is $45.00.") != add(store, "The price is $46.00.")


def test_saving_the_same_text_again_keeps_the_first_record(store: SnapshotStore) -> None:
    add(store)
    add(store, received=f.FILED_AT + timedelta(days=1))
    refs: tuple[DocumentRef, ...] = store.documents(DEAL, f.AS_OF)
    assert [ref.received_at for ref in refs] == [f.FILED_AT]


def test_blank_documents_are_rejected(store: SnapshotStore) -> None:
    with pytest.raises(ValueError, match="blank"):
        add(store, " \n ")


@pytest.mark.parametrize("table", ["documents", "deal_cards", "runs"])
@pytest.mark.parametrize("action", ["UPDATE {} SET rowid = 99", "DELETE FROM {}"])
def test_saved_rows_cannot_be_changed_or_deleted(tmp_path: Path, table: str, action: str) -> None:
    path = tmp_path / "store.sqlite"
    with SnapshotStore(path) as store:
        doc_id = add(store)
        store.add_deal_card(card(doc_id))
        store.save_forecast(forecast(doc_id))
    db = sqlite3.connect(path)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        db.execute(action.format(table))
    db.close()


def test_records_survive_reopening_the_file(tmp_path: Path) -> None:
    path = tmp_path / "store.sqlite"
    with SnapshotStore(path) as store:
        doc_id = add(store)
        record = forecast(doc_id)
        store.save_forecast(record)
    with SnapshotStore(path) as store:
        assert store.forecast(record.run_id) == record


# --- Deal cards -------------------------------------------------------------------------


def test_replay_gets_the_latest_card_it_could_have_known(store: SnapshotStore) -> None:
    doc_id = add(store)
    raised_at = f.AS_OF
    store.add_deal_card(card(doc_id, cash_per_share="47.00", as_of=raised_at))
    store.add_deal_card(card(doc_id, cash_per_share="45.00", as_of=raised_at - timedelta(days=5)))
    assert str(store.deal_card(DEAL, raised_at - MINUTE).cash_per_share) == "45.00"
    assert str(store.deal_card(DEAL, raised_at).cash_per_share) == "47.00"
    with pytest.raises(NotAvailable):
        store.deal_card(DEAL, raised_at - timedelta(days=6))


def test_card_cannot_cite_a_source_received_later(store: SnapshotStore) -> None:
    doc_id = add(store, received=f.AS_OF + MINUTE)
    with pytest.raises(RejectedRecord, match="source"):
        store.add_deal_card(card(doc_id))


def test_card_cannot_be_replaced(store: SnapshotStore) -> None:
    doc_id = add(store)
    store.add_deal_card(card(doc_id))
    with pytest.raises(RejectedRecord, match="already has a card"):
        store.add_deal_card(card(doc_id, cash_per_share="47.00"))


# --- Quotes -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "quote", "found"),
    [
        ("Holders receive\n   $45.10 in cash.", "receive $45.10 in cash", True),
        ("Holders receive $45.10 in cash.", "receive $46.10 in cash", False),
        ("Holders receive $45.10 in cash.", "Holders receive $45", False),
        ("The fee is $240,000,000 in total.", "000,000 in total", False),
        ("It has uncommitted debt financing.", "committed debt financing", False),
        ("Closing is conditional on a vote.", "Closing is condition", False),
        ("Financing is committed.", "financing is committed", False),
        ("Financing is committed.", "Financing is committed", True),
    ],
)
def test_quotes_must_match_word_for_word(text: str, quote: str, found: bool) -> None:
    assert contains_quote(text, quote) is found


# --- Run records --------------------------------------------------------------------------


def test_forecast_with_an_invented_quote_is_rejected(store: SnapshotStore) -> None:
    doc_id = add(store)
    with pytest.raises(RejectedRecord, match="quote is not in the document"):
        store.save_forecast(forecast(doc_id, quote="Parent has no financing at all."))


@pytest.mark.parametrize("make", [forecast, check])
def test_run_cannot_have_seen_a_later_document(store: SnapshotStore, make: Any) -> None:
    early = add(store)
    store.save_forecast(forecast(early))
    late = add(store, f"Later. {f.QUOTE}", received=f.AS_OF + MINUTE)
    record = make(late, run_id="run-late")
    save = store.save_forecast if isinstance(record, ForecastRecord) else store.save_check
    with pytest.raises(RejectedRecord, match="no document"):
        save(record)


def test_run_ids_cannot_be_reused(store: SnapshotStore) -> None:
    doc_id = add(store)
    store.save_forecast(forecast(doc_id))
    with pytest.raises(RejectedRecord, match="already saved"):
        store.save_forecast(forecast(doc_id))


def test_check_is_saved_when_it_matches_its_forecast(store: SnapshotStore) -> None:
    doc_id = add(store)
    store.save_forecast(forecast(doc_id))
    record = check(doc_id)
    store.save_check(record)
    assert store.check(record.run_id) == record


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"claim_id": "c99"}, "never made these claims"),
        ({"quote": "Parent has no financing at all."}, "quote is not in the document"),
        ({"forecast_run_id": "run-9999"}, "no forecast"),
        ({"deal_id": "another-deal"}, "different deal_id"),
        ({"as_of": f.AS_OF - timedelta(days=1)}, "different as_of"),
        ({"condition": "placebo"}, "different condition"),
    ],
)
def test_check_must_match_its_forecast(
    store: SnapshotStore, overrides: dict[str, Any], message: str
) -> None:
    doc_id = add(store)
    store.save_forecast(forecast(doc_id))
    with pytest.raises(RejectedRecord, match=message):
        store.save_check(check(doc_id, **overrides))
