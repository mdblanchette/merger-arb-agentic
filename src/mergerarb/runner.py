"""Runs the forecaster and the checker, and saves what they did.

The model supplies only its output. Everything else on the record comes from here.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from mergerarb.agents import AgentConfig, AgentResult, run_agent
from mergerarb.schemas import (
    CheckOutput,
    CheckRecord,
    Claim,
    ForecastOutput,
    ForecastRecord,
)
from mergerarb.store import SnapshotStore
from mergerarb.tools import DealTools

FORECASTER_PROMPT = """\
You estimate how a merger will end. It either closes or terminates.
Use the tools to read the deal card, the documents and the prices.
Answer in JSON with your odds, an expected close date and your claims.
Each claim must cite a document you opened and quote it exactly."""

CHECKER_PROMPT = """\
You check claims about a merger. Do not trust the forecaster.
Use the tools to read the documents, including any newer than the one cited.
Answer in JSON with one verdict per claim: supported, contradicted, outdated or
not_found. Every verdict except not_found needs a document and an exact quote."""

NOT_CALLED = "not-called"
"""Model name on a check with a budget of zero, where no model runs."""


class UnverifiedDealCard(ValueError):
    """The deal card has not been checked by hand."""


def select_claims(claims: tuple[Claim, ...], budget: int) -> tuple[Claim, ...]:
    """Choose which claims to check. For now, simply the first ones listed."""
    if budget < 0:
        raise ValueError("budget cannot be negative")
    return claims[:budget]


def run_forecast(
    store: SnapshotStore, agent: AgentConfig, deal_id: str, as_of: datetime, *, condition: str
) -> ForecastRecord:
    """Forecast one deal as of one moment and save the record."""
    tools = DealTools(store, deal_id, as_of)
    if not tools.get_deal_card().human_verified:
        raise UnverifiedDealCard(f"check the card for {deal_id} by hand before using it")
    started_at = datetime.now(UTC)
    result = run_agent(agent, f"Forecast deal {deal_id} as of {as_of.isoformat()}.", tools)
    record = ForecastRecord(
        run_id=_new_run_id("forecast"),
        deal_id=deal_id,
        as_of=as_of,
        condition=condition,
        model_id=result.model_id,
        prompt_version=agent.prompt_version,
        temperature=agent.temperature,
        documents_seen=tools.documents_opened,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        output=ForecastOutput.model_validate_json(result.answer),
    )
    store.save_forecast(record)
    return record


def run_check(
    store: SnapshotStore, agent: AgentConfig, forecast: ForecastRecord, *, budget: int
) -> CheckRecord:
    """Check up to budget claims from a forecast and save the record.

    The checker works from the same deal, moment and condition as the forecast.
    """
    selected = select_claims(forecast.output.claims, budget)
    tools = DealTools(store, forecast.deal_id, forecast.as_of)
    started_at = datetime.now(UTC)
    if selected:
        task = "[" + ",".join(claim.model_dump_json() for claim in selected) + "]"
        result = run_agent(agent, task, tools)
    else:
        result = AgentResult('{"items": []}', NOT_CALLED, input_tokens=0, output_tokens=0)
    record = CheckRecord(
        run_id=_new_run_id("check"),
        deal_id=forecast.deal_id,
        as_of=forecast.as_of,
        condition=forecast.condition,
        model_id=result.model_id,
        prompt_version=agent.prompt_version,
        temperature=agent.temperature,
        documents_seen=tools.documents_opened,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        forecast_run_id=forecast.run_id,
        claims_selected=tuple(claim.claim_id for claim in selected),
        output=CheckOutput.model_validate_json(result.answer),
    )
    store.save_check(record)
    return record


def _new_run_id(kind: str) -> str:
    return f"{kind}-{uuid4().hex[:12]}"
