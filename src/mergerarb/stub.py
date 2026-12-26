"""Fake models that follow a script, for tests and the demo.

They do not reason. Each looks for a fixed list of quotes in whatever the tools
return, so what they say depends only on what they were allowed to see. They use
the same interface, tools and checks as a real model will.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from mergerarb.agents import Answer, Reply, Request, ToolCall, ToolTurn
from mergerarb.schemas import FactType
from mergerarb.store import contains_quote
from mergerarb.tools import PRICE_FORM


@dataclass(frozen=True)
class StubFact:
    fact_type: FactType
    statement: str
    quote: str
    superseded_by: str | None = None
    """A quote that makes this fact outdated, if the checker finds it."""
    close_effect: float = 0.0
    """How much finding this fact moves the odds of closing."""


def _next_lookup(turns: Sequence[ToolTurn]) -> ToolCall | None:
    """The deal card, the document list, the prices, then every section of every filing."""
    results = {turn.call.name: turn.result for turn in turns}
    for name in ("get_deal_card", "list_documents", "get_prices"):
        if name not in results:
            return ToolCall(name)
    for ref in json.loads(results["list_documents"]):
        if ref["form_type"] == PRICE_FORM:
            continue
        read = _sections(turns, ref["doc_id"])
        if not read or len(read) < read[0]["total_sections"]:
            return ToolCall("read_section", {"doc_id": ref["doc_id"], "section": len(read) + 1})
    return None


def _sections(turns: Sequence[ToolTurn], doc_id: str) -> list[dict[str, Any]]:
    return [
        json.loads(turn.result)
        for turn in turns
        if turn.call.name == "read_section" and turn.call.arguments["doc_id"] == doc_id
    ]


def _find(turns: Sequence[ToolTurn], quote: str) -> str | None:
    """The ID of the first document read that contains the quote."""
    for turn in turns:
        if turn.call.name == "read_section":
            section = json.loads(turn.result)
            if contains_quote(section["text"], quote):
                return str(section["doc_id"])
    return None


def _reply(request: Request, model_id: str, action: ToolCall | Answer) -> Reply:
    """Token counts are rough: about four characters each."""
    seen = request.prompt + request.task + "".join(turn.result for turn in request.turns)
    said = action.text if isinstance(action, Answer) else action.name
    return Reply(action, model_id, len(seen) // 4, len(said) // 4)


@dataclass(frozen=True)
class StubForecaster:
    facts: tuple[StubFact, ...]
    base_close: float
    expected_close: date

    def reply(self, request: Request) -> Reply:
        lookup = _next_lookup(request.turns)
        return _reply(request, "stub-forecaster", lookup or self._answer(request.turns))

    def _answer(self, turns: Sequence[ToolTurn]) -> Answer:
        found = [(fact, _find(turns, fact.quote)) for fact in self.facts]
        known = [(fact, doc_id) for fact, doc_id in found if doc_id is not None]
        close = round(self.base_close + sum(fact.close_effect for fact, _ in known), 2)
        claims = [
            {
                "claim_id": f"c{number}",
                "fact_type": fact.fact_type,
                "statement": fact.statement,
                "doc_id": doc_id,
                "quote": fact.quote,
            }
            for number, (fact, doc_id) in enumerate(known, start=1)
        ]
        output = {
            "probabilities": {"close": close, "terminate": round(1 - close, 2)},
            "expected_close": self.expected_close.isoformat(),
            "claims": claims,
            "rationale": "Scripted answer from a fake model.",
        }
        return Answer(json.dumps(output))


@dataclass(frozen=True)
class StubChecker:
    facts: tuple[StubFact, ...]

    def reply(self, request: Request) -> Reply:
        lookup = _next_lookup(request.turns)
        return _reply(request, "stub-checker", lookup or self._answer(request))

    def _answer(self, request: Request) -> Answer:
        items = [self._verdict(claim, request.turns) for claim in json.loads(request.task)]
        return Answer(json.dumps({"items": items}))

    def _verdict(self, claim: dict[str, str], turns: Sequence[ToolTurn]) -> dict[str, str]:
        newer = next((f.superseded_by for f in self.facts if f.quote == claim["quote"]), None)
        for verdict, quote in (("outdated", newer), ("supported", claim["quote"])):
            doc_id = _find(turns, quote) if quote else None
            if quote and doc_id:
                return {
                    "claim_id": claim["claim_id"],
                    "verdict": verdict,
                    "evidence_doc_id": doc_id,
                    "evidence_quote": quote,
                }
        return {"claim_id": claim["claim_id"], "verdict": "not_found"}
