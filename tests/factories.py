"""Valid payloads for each schema. Tests override fields to build invalid cases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

AS_OF = datetime(2026, 12, 1, 21, 30, tzinfo=UTC)
FILED_AT = AS_OF - timedelta(days=10)
QUOTE = "Parent has obtained committed debt financing from the Lenders."


def doc_id(label: str) -> str:
    return "sha256:" + sha256(label.encode()).hexdigest()


def document(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "doc_id": doc_id("merger-agreement"),
        "form_type": "8-K",
        "accession_number": "0001193125-26-123456",
        "source_url": "https://www.sec.gov/Archives/edgar/data/0000000000/example.htm",
        "filed_at": FILED_AT,
        "received_at": FILED_AT + timedelta(minutes=5),
    }
    return payload | overrides


def deal_card(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "deal_id": "acme-globex-2026",
        "target_name": "Acme Corp",
        "target_cik": "0000123456",
        "target_ticker": "ACME",
        "acquirer_name": "Globex Holdings",
        "acquirer_cik": None,
        "announced_on": "2026-11-20",
        "consideration": "cash",
        "cash_per_share": "45.50",
        "target_termination_fee": "120000000",
        "reverse_termination_fee": "240000000",
        "outside_date": "2027-08-20",
        "approvals": [{"authority": "HSR", "status": "pending"}],
        "financing_condition": False,
        "shareholder_vote_required": True,
        "sources": [doc_id("merger-agreement")],
        "as_of": AS_OF,
        "human_verified": True,
    }
    return payload | overrides


def claim(claim_id: str = "c1", doc_label: str = "merger-agreement") -> dict[str, Any]:
    return {
        "claim_id": claim_id,
        "fact_type": "financing",
        "statement": "The buyer has committed debt financing.",
        "doc_id": doc_id(doc_label),
        "quote": QUOTE,
    }


def forecast_output(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "probabilities": {"close": 0.86, "terminate": 0.09, "revise": 0.05},
        "expected_close": "2027-03-31",
        "claims": [claim("c1"), claim("c2")],
        "rationale": "Financing is committed and only routine approvals remain.",
    }
    return payload | overrides


def _run_meta(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": "run-0001",
        "deal_id": "acme-globex-2026",
        "as_of": AS_OF,
        "condition": "clean",
        "model_id": "stub-model-2026-12-01",
        "prompt_version": "forecaster@abc1234",
        "temperature": 0.0,
        "documents_seen": [doc_id("merger-agreement")],
        "input_tokens": 28_000,
        "output_tokens": 1_500,
        "started_at": AS_OF,
        "finished_at": AS_OF + timedelta(seconds=40),
    }
    return payload | overrides


def forecast_record(**overrides: Any) -> dict[str, Any]:
    return _run_meta(output=forecast_output()) | overrides


def check_item(claim_id: str = "c1", verdict: str = "supported") -> dict[str, Any]:
    item: dict[str, Any] = {"claim_id": claim_id, "verdict": verdict}
    if verdict != "not_found":
        item |= {"evidence_doc_id": doc_id("merger-agreement"), "evidence_quote": QUOTE}
    return item


def check_record(**overrides: Any) -> dict[str, Any]:
    payload = _run_meta(
        run_id="run-0002",
        forecast_run_id="run-0001",
        claims_selected=["c1", "c2"],
        output={"items": [check_item("c1"), check_item("c2", "not_found")]},
    )
    return payload | overrides
