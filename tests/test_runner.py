from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from pydantic import ValidationError

from mergerarb.agents import AgentConfig, AgentFailed, Answer, Reply, Request, ToolCall
from mergerarb.demo import CHECKER, FORECASTER
from mergerarb.demo_deal import AFTER, AGREEMENT, BEFORE, DEAL_ID, SECOND_REQUEST
from mergerarb.runner import NOT_CALLED, UnverifiedDealCard, run_check, run_forecast
from mergerarb.schemas import DealCard
from mergerarb.store import NotAvailable, RejectedRecord, SnapshotStore, content_id
from tests import factories as f

AGREEMENT_ID = content_id(AGREEMENT)
QUOTE = "Globex has obtained committed debt financing from its lenders."


@dataclass
class Scripted:
    """Plays back fixed actions and keeps every request it was sent."""

    actions: Sequence[ToolCall | Answer]
    requests: list[Request] = field(default_factory=list)

    def reply(self, request: Request) -> Reply:
        self.requests.append(request)
        action = self.actions[min(len(self.requests), len(self.actions)) - 1]
        return Reply(action, "scripted-2026-12", input_tokens=100, output_tokens=10)


def read(doc_id: str) -> ToolCall:
    return ToolCall("read_section", {"doc_id": doc_id})


def answer(doc_id: str = AGREEMENT_ID, quote: str = QUOTE, **overrides: Any) -> Answer:
    claim = f.claim("c1") | {"doc_id": doc_id, "quote": quote}
    return Answer(json.dumps(f.forecast_output(claims=[claim], **overrides)))


def agent(*actions: ToolCall | Answer, **settings: Any) -> tuple[AgentConfig, Scripted]:
    model = Scripted(actions)
    return AgentConfig(role="forecaster", model=model, prompt="Forecast.", **settings), model


def run_count(store: SnapshotStore) -> int:
    return int(store._db.execute("SELECT count(*) FROM runs").fetchone()[0])


# --- Forecasts ----------------------------------------------------------------------------


def test_harness_fills_in_everything_but_the_output(demo_store: SnapshotStore) -> None:
    config, model = agent(read(AGREEMENT_ID), answer(), temperature=0.3)
    record = run_forecast(demo_store, config, DEAL_ID, BEFORE, condition="placebo")
    assert (record.deal_id, record.as_of, record.condition) == (DEAL_ID, BEFORE, "placebo")
    assert (record.model_id, record.temperature) == ("scripted-2026-12", 0.3)
    assert record.prompt_version == config.prompt_version
    assert record.documents_seen == (AGREEMENT_ID,)
    assert (record.input_tokens, record.output_tokens) == (200, 20)
    assert [request.temperature for request in model.requests] == [0.3, 0.3]
    assert demo_store.forecast(record.run_id) == record


def test_model_sees_the_result_of_each_tool_it_used(demo_store: SnapshotStore) -> None:
    config, model = agent(read(AGREEMENT_ID), answer())
    run_forecast(demo_store, config, DEAL_ID, BEFORE, condition="clean")
    assert model.requests[0].turns == ()
    (turn,) = model.requests[1].turns
    assert QUOTE in json.loads(turn.result)["text"]


@pytest.mark.parametrize(
    ("actions", "error", "message"),
    [
        ([answer()], ValidationError, "not shown"),
        ([read(AGREEMENT_ID), answer(quote="Globex has no financing.")], RejectedRecord, "quote"),
        ([read(AGREEMENT_ID), answer(as_of="2020-01-01T00:00:00Z")], ValidationError, "as_of"),
        ([read(AGREEMENT_ID), Answer("I think it closes.")], ValidationError, "JSON"),
    ],
    ids=["never-opened", "invented-quote", "sets-own-date", "not-json"],
)
def test_bad_answers_are_rejected_and_not_saved(
    demo_store: SnapshotStore,
    actions: list[ToolCall | Answer],
    error: type[Exception],
    message: str,
) -> None:
    config, _ = agent(*actions)
    with pytest.raises(error, match=message):
        run_forecast(demo_store, config, DEAL_ID, BEFORE, condition="clean")
    assert run_count(demo_store) == 0


def test_a_later_document_cannot_be_opened_even_by_its_exact_id(demo_store: SnapshotStore) -> None:
    later = content_id(SECOND_REQUEST)
    config, model = agent(read(later), read(AGREEMENT_ID), answer())
    record = run_forecast(demo_store, config, DEAL_ID, BEFORE, condition="clean")
    assert model.requests[1].turns[0].result.startswith("error: no document")
    assert later not in record.documents_seen


def test_agent_that_never_answers_is_stopped(demo_store: SnapshotStore) -> None:
    config, model = agent(ToolCall("list_documents"), max_turns=5)
    with pytest.raises(AgentFailed, match="no answer in 5 turns"):
        run_forecast(demo_store, config, DEAL_ID, BEFORE, condition="clean")
    assert len(model.requests) == 5


def test_unverified_card_stops_the_run_before_the_model_is_called(
    demo_store: SnapshotStore,
) -> None:
    card = demo_store.deal_card(DEAL_ID, BEFORE).model_dump()
    demo_store.add_deal_card(
        DealCard.model_validate(card | {"as_of": BEFORE, "human_verified": False})
    )
    config, model = agent(answer())
    with pytest.raises(UnverifiedDealCard):
        run_forecast(demo_store, config, DEAL_ID, BEFORE, condition="clean")
    assert model.requests == []


def test_deal_without_a_card_cannot_be_run(demo_store: SnapshotStore) -> None:
    config, _ = agent(answer())
    with pytest.raises(NotAvailable, match="no deal card"):
        run_forecast(demo_store, config, "another-deal", BEFORE, condition="clean")


def test_prompt_version_follows_the_prompt() -> None:
    changed = replace(FORECASTER, prompt=FORECASTER.prompt + " Be brief.")
    assert changed.prompt_version != FORECASTER.prompt_version
    assert FORECASTER.prompt_version.startswith("forecaster@")


# --- Checks ---------------------------------------------------------------------------------


def test_budget_sets_how_many_claims_are_checked(demo_store: SnapshotStore) -> None:
    forecast = run_forecast(demo_store, FORECASTER, DEAL_ID, AFTER, condition="placebo")
    check = run_check(demo_store, CHECKER, forecast, budget=2)
    assert check.claims_selected == ("c1", "c2")
    assert (check.as_of, check.condition) == (forecast.as_of, "placebo")
    assert demo_store.check(check.run_id) == check
    everything = run_check(demo_store, CHECKER, forecast, budget=99)
    assert len(everything.claims_selected) == len(forecast.output.claims)


def test_zero_budget_saves_a_record_without_calling_the_model(demo_store: SnapshotStore) -> None:
    forecast = run_forecast(demo_store, FORECASTER, DEAL_ID, AFTER, condition="clean")
    config, model = agent(Answer("never used"))
    check = run_check(demo_store, config, forecast, budget=0)
    assert model.requests == []
    assert (check.model_id, check.input_tokens) == (NOT_CALLED, 0)
    assert (check.claims_selected, check.output.items) == ((), ())
    assert demo_store.check(check.run_id) == check


def test_negative_budget_is_rejected(demo_store: SnapshotStore) -> None:
    forecast = run_forecast(demo_store, FORECASTER, DEAL_ID, AFTER, condition="clean")
    with pytest.raises(ValueError, match="negative"):
        run_check(demo_store, CHECKER, forecast, budget=-1)
