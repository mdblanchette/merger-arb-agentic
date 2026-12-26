"""One made-up deal, run from start to finish with fake models.

    uv run python -m mergerarb.demo
    uv run python -m mergerarb.demo --as-of 2026-04-10T12:00-04:00 --budget 1

The key moment is April 15, 2026. A filing goes to the SEC at 4:05pm but reaches
this system at 6:00pm, so a run as of 5:00pm must not see it.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path

from pydantic import ValidationError

from mergerarb.agents import AgentConfig
from mergerarb.demo_deal import AFTER, BEFORE, DEAL_ID, load_deal
from mergerarb.runner import (
    CHECKER_PROMPT,
    FORECASTER_PROMPT,
    run_check,
    run_forecast,
)
from mergerarb.schemas import EASTERN, CheckRecord, FactType, ForecastRecord
from mergerarb.store import NotAvailable, SnapshotStore
from mergerarb.stub import StubChecker, StubFact, StubForecaster
from mergerarb.tools import DealTools

DEMO_PATH = Path("data/demo.sqlite")
"""Replaced on every run of the demo."""


FACTS = (
    StubFact(
        FactType.OTHER,
        "The deal should close in the second quarter of 2026.",
        "The parties expect to close in the second quarter of 2026.",
        superseded_by="The parties now expect to close in the fourth quarter of 2026.",
    ),
    StubFact(
        FactType.FINANCING,
        "The buyer has committed debt financing.",
        "Globex has obtained committed debt financing from its lenders.",
    ),
    StubFact(
        FactType.PRICE_TERMS,
        "Acme shareholders receive $45.00 in cash per share.",
        "the right to receive $45.00 in cash",
    ),
    StubFact(
        FactType.SHAREHOLDER_VOTE,
        "The Acme board supports the merger.",
        "The Acme board unanimously recommends a vote for the merger.",
    ),
    StubFact(
        FactType.ANTITRUST,
        "The FTC has opened an in-depth review.",
        "additional information from the Federal Trade Commission",
        close_effect=-0.17,
    ),
)

FORECASTER = AgentConfig(
    role="forecaster",
    model=StubForecaster(FACTS, base_close=0.92, expected_close=date(2026, 6, 30)),
    prompt=FORECASTER_PROMPT,
)
CHECKER = AgentConfig(role="checker", model=StubChecker(FACTS), prompt=CHECKER_PROMPT)


def describe(store: SnapshotStore, forecast: ForecastRecord, check: CheckRecord) -> str:
    """The run as readable text, built from the saved records."""
    tools = DealTools(store, forecast.deal_id, forecast.as_of)
    card = tools.get_deal_card()
    refs = {ref.doc_id: ref for ref in tools.list_documents()}
    names = {doc_id: f"{ref.form_type} filed {ref.filed_at:%b %d}" for doc_id, ref in refs.items()}
    verdicts = {item.claim_id: item for item in check.output.items}
    odds = forecast.output.probabilities
    lines = [
        f"RUN AS OF {forecast.as_of.astimezone(EASTERN):%b %d, %Y %I:%M%p} Eastern",
        "",
        f"  Deal card dated {card.as_of.astimezone(EASTERN):%b %d}: "
        f"${card.cash_per_share} cash, outside date {card.outside_date}",
        "",
        "  Documents visible",
        *(
            f"    {names[doc_id]:<24} received {ref.received_at.astimezone(EASTERN):%b %d %I:%M%p}"
            for doc_id, ref in refs.items()
        ),
        "",
        f"  Forecast ({forecast.model_id}): close {odds.close:.0%}, terminate {odds.terminate:.0%}",
        "",
        f"  Claims, with {len(check.claims_selected)} checked ({check.model_id})",
    ]
    for claim in forecast.output.claims:
        item = verdicts.get(claim.claim_id)
        verdict = item.verdict.value if item else "not checked"
        lines.append(f"    {claim.claim_id}  {verdict:<12} {claim.statement}")
        if item and item.evidence_doc_id and item.evidence_doc_id != claim.doc_id:
            lines.append(f'{"":21}{names[item.evidence_doc_id]}: "{item.evidence_quote}"')
    lines += ["", f"  Saved {forecast.run_id} and {check.run_id}"]
    return "\n".join(lines)


def _aware(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise argparse.ArgumentTypeError("add a timezone, as in 2026-04-15T17:00-04:00")
    return moment


def _budget(text: str) -> int:
    budget = int(text)
    if budget < 0:
        raise argparse.ArgumentTypeError("cannot be negative")
    return budget


def main(arguments: Sequence[str] | None = None, path: Path = DEMO_PATH) -> None:
    parser = argparse.ArgumentParser(description="Run one made-up deal with fake models.")
    parser.add_argument("--as-of", type=_aware, help="run once at this moment")
    parser.add_argument("--budget", type=_budget, default=3, help="how many claims to check")
    options = parser.parse_args(arguments)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with SnapshotStore(path) as store:
        load_deal(store)
        for as_of in [options.as_of] if options.as_of else [BEFORE, AFTER]:
            try:
                forecast = run_forecast(store, FORECASTER, DEAL_ID, as_of, condition="clean")
            except (NotAvailable, ValidationError) as error:
                parser.exit(1, f"cannot run as of {as_of}: {error}\n")
            check = run_check(store, CHECKER, forecast, budget=options.budget)
            print(describe(store, forecast, check), end="\n\n")


if __name__ == "__main__":
    main()
