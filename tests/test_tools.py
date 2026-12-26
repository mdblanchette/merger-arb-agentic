from __future__ import annotations

import json
from datetime import timedelta

import pytest

from mergerarb.demo_deal import AFTER, BEFORE, DEAL_ID
from mergerarb.store import NotAvailable, SnapshotStore
from mergerarb.tools import DealTools, split_sections
from tests import factories as f


def test_tools_show_only_what_was_known(demo_store: SnapshotStore) -> None:
    before, after = (DealTools(demo_store, DEAL_ID, as_of) for as_of in (BEFORE, AFTER))
    assert len(before.list_documents()) == 3
    assert len(after.list_documents()) == 5
    assert str(before.get_deal_card().outside_date) == "2026-12-02"
    assert str(after.get_deal_card().outside_date) == "2027-03-02"
    assert [str(p.on) for p in before.get_prices().prices][-1] == "2026-04-14"
    assert [str(p.on) for p in after.get_prices().prices][-1] == "2026-04-16"


@pytest.mark.parametrize("name", ["get_deal_card", "list_documents", "get_prices", "read_section"])
@pytest.mark.parametrize("extra", [{"as_of": "2027-01-01T00:00:00Z"}, {"deal_id": "other-deal"}])
def test_a_model_cannot_choose_the_date_or_the_deal(
    demo_store: SnapshotStore, name: str, extra: dict[str, object]
) -> None:
    tools = DealTools(demo_store, DEAL_ID, BEFORE)
    needed = {"doc_id": tools.list_documents()[0].doc_id} if name == "read_section" else {}
    assert not tools.call(name, needed).startswith("error")
    result = tools.call(name, needed | extra)
    assert result.startswith("error")
    assert "Extra inputs are not permitted" in result


def test_only_opened_documents_are_logged(demo_store: SnapshotStore) -> None:
    tools = DealTools(demo_store, DEAL_ID, BEFORE)
    agreement, _, prices = tools.list_documents()
    tools.get_deal_card()
    assert list(tools.documents_opened) == []
    tools.get_prices()
    tools.read_section(agreement.doc_id)
    tools.read_section(agreement.doc_id)
    assert tools.documents_opened == (prices.doc_id, agreement.doc_id)


def test_a_failed_read_is_not_logged_as_opened(demo_store: SnapshotStore) -> None:
    second_request = DealTools(demo_store, DEAL_ID, AFTER).list_documents()[3]
    tools = DealTools(demo_store, DEAL_ID, BEFORE)
    assert tools.call("read_section", {"doc_id": second_request.doc_id}).startswith("error")
    first = tools.list_documents()[0].doc_id
    assert "the last is 1" in tools.call("read_section", {"doc_id": first, "section": 2})
    assert tools.documents_opened == ()


def test_unknown_tools_are_reported_to_the_model(demo_store: SnapshotStore) -> None:
    tools = DealTools(demo_store, DEAL_ID, BEFORE)
    assert tools.call("place_order", {}) == "error: there is no tool called 'place_order'"


def test_missing_prices_are_reported() -> None:
    with SnapshotStore() as empty, pytest.raises(NotAvailable, match="no prices"):
        DealTools(empty, DEAL_ID, f.AS_OF).get_prices()


def test_long_documents_are_read_in_sections(demo_store: SnapshotStore) -> None:
    text = "\n\n".join(f"Paragraph {n}. " + "word " * 300 for n in range(6))
    ref = demo_store.add_document(
        DEAL_ID,
        text,
        form_type="8-K",
        source_url="https://example.com/long",
        filed_at=BEFORE - timedelta(hours=1),
        received_at=BEFORE,
    )
    tools = DealTools(demo_store, DEAL_ID, BEFORE)
    first = json.loads(tools.call("read_section", {"doc_id": ref.doc_id}))
    assert first["total_sections"] > 1
    last = tools.read_section(ref.doc_id, first["total_sections"])
    assert "Paragraph 0." in first["text"]
    assert "Paragraph 5." in last.text


def test_sections_keep_paragraphs_whole_and_lose_nothing() -> None:
    assert split_sections("aaa\n\nbbb\n\nccc", limit=8) == ["aaa\n\nbbb", "ccc"]
    assert split_sections("a" * 20, limit=8) == ["a" * 8, "a" * 8, "a" * 4]
