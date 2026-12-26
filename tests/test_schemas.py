from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from mergerarb.schemas import (
    CheckItem,
    CheckOutput,
    CheckRecord,
    Claim,
    DealCard,
    DocumentRef,
    FactType,
    ForecastOutput,
    ForecastRecord,
    OutcomeProbabilities,
)
from tests import factories as f

VALID_CASES: list[tuple[type[BaseModel], Callable[..., dict[str, Any]]]] = [
    (DocumentRef, f.document),
    (DealCard, f.deal_card),
    (ForecastOutput, f.forecast_output),
    (ForecastRecord, f.forecast_record),
    (CheckRecord, f.check_record),
]


@pytest.mark.parametrize(("model", "payload"), VALID_CASES)
def test_valid_payloads_parse(
    model: type[BaseModel], payload: Callable[..., dict[str, Any]]
) -> None:
    model.model_validate(payload())


@pytest.mark.parametrize(("model", "payload"), VALID_CASES)
def test_records_round_trip_through_json(
    model: type[BaseModel], payload: Callable[..., dict[str, Any]]
) -> None:
    original = model.model_validate(payload())
    assert model.model_validate_json(original.model_dump_json()) == original


def test_models_are_frozen_and_reject_unknown_fields() -> None:
    card = DealCard.model_validate(f.deal_card())
    with pytest.raises(ValidationError, match="frozen"):
        card.target_name = "Changed"  # type: ignore[misc]
    with pytest.raises(ValidationError, match="Extra inputs"):
        DealCard.model_validate(f.deal_card(rumor="maybe"))


# --- Identifiers ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("doc_id", "sha256:abc123"),  # hash too short
        ("doc_id", "a" * 64),  # no sha256: prefix
        ("accession_number", "0001193125-2026-123456"),  # four-digit year
    ],
)
def test_malformed_document_identifiers_are_rejected(field: str, value: str) -> None:
    with pytest.raises(ValidationError, match="should match pattern"):
        DocumentRef.model_validate(f.document(**{field: value}))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("deal_id", "Acme Globex"),
        ("target_cik", "123456"),  # leading zeros missing
        ("acquirer_cik", "123456"),
        ("target_ticker", "acme"),
    ],
)
def test_malformed_deal_identifiers_are_rejected(field: str, value: str) -> None:
    with pytest.raises(ValidationError, match="should match pattern"):
        DealCard.model_validate(f.deal_card(**{field: value}))


# --- Labels: forgive formatting, reject meaning --------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("financing", FactType.FINANCING),
        ("Financing", FactType.FINANCING),
        (" FINANCING ", FactType.FINANCING),
        ("Shareholder Vote", FactType.SHAREHOLDER_VOTE),
        ("shareholder-vote", FactType.SHAREHOLDER_VOTE),
    ],
)
def test_label_formatting_is_forgiven(raw: str, expected: FactType) -> None:
    claim = Claim.model_validate(f.claim() | {"fact_type": raw})
    assert claim.fact_type is expected
    assert claim.model_dump(mode="json")["fact_type"] == expected.value


@pytest.mark.parametrize("raw", ["funding", "debt financing", "", 3, None])
def test_different_words_are_still_rejected(raw: object) -> None:
    with pytest.raises(ValidationError, match="fact_type"):
        Claim.model_validate(f.claim() | {"fact_type": raw})


def test_only_changed_labels_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("INFO", logger="mergerarb.schemas"):
        Claim.model_validate(f.claim())
        assert caplog.records == []
        Claim.model_validate(f.claim() | {"fact_type": "Financing"})
    assert "normalized FactType label 'Financing' to 'financing'" in caplog.text


# --- Point-in-time rules -----------------------------------------------------------


def test_naive_datetimes_are_rejected() -> None:
    naive = datetime(2026, 11, 21, 12, 0)  # noqa: DTZ001 - deliberately naive
    with pytest.raises(ValidationError, match="timezone"):
        DocumentRef.model_validate(f.document(filed_at=naive))


def test_document_cannot_be_received_before_it_was_filed() -> None:
    with pytest.raises(ValidationError, match="received_at"):
        DocumentRef.model_validate(f.document(received_at=f.FILED_AT - timedelta(seconds=1)))


def test_document_can_be_received_the_moment_it_is_filed() -> None:
    DocumentRef.model_validate(f.document(received_at=f.FILED_AT))


def test_visibility_uses_received_time_not_filed_time() -> None:
    received = f.FILED_AT + timedelta(days=2)
    doc = DocumentRef.model_validate(f.document(received_at=received))
    assert not doc.visible_at(f.FILED_AT + timedelta(days=1))
    assert doc.visible_at(received)


def test_visibility_rejects_naive_as_of() -> None:
    doc = DocumentRef.model_validate(f.document())
    with pytest.raises(ValueError, match="timezone"):
        doc.visible_at(datetime(2026, 12, 1, 12, 0))  # noqa: DTZ001 - deliberately naive


# --- Deal card -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"cash_per_share": None},
        {"exchange_ratio": "0.5"},
        {"consideration": "stock"},
        {"consideration": "mixed"},
    ],
)
def test_deal_terms_must_match_consideration(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="missing or extra"):
        DealCard.model_validate(f.deal_card(**overrides))


def test_stock_and_mixed_deals_parse_with_matching_terms() -> None:
    DealCard.model_validate(
        f.deal_card(consideration="stock", cash_per_share=None, exchange_ratio="0.75")
    )
    DealCard.model_validate(f.deal_card(consideration="mixed", exchange_ratio="0.25"))


def test_outside_date_must_follow_announcement() -> None:
    with pytest.raises(ValidationError, match="outside_date"):
        DealCard.model_validate(f.deal_card(outside_date="2026-11-01"))


def test_card_cannot_predate_the_announcement() -> None:
    with pytest.raises(ValidationError, match="before the deal was announced"):
        DealCard.model_validate(f.deal_card(as_of="2026-11-19T12:00:00-05:00"))


@pytest.mark.parametrize("as_of", ["2026-11-19T20:00:00-05:00", "2026-11-20T01:00:00Z"])
def test_announcement_check_uses_the_eastern_date(as_of: str) -> None:
    """Both are 8pm in New York the evening before, so both are too early."""
    with pytest.raises(ValidationError, match="before the deal was announced"):
        DealCard.model_validate(f.deal_card(as_of=as_of))


def test_card_is_allowed_from_midnight_eastern_on_announcement_day() -> None:
    DealCard.model_validate(f.deal_card(as_of="2026-11-20T05:00:00Z"))


def test_card_needs_at_least_one_source() -> None:
    with pytest.raises(ValidationError, match="at least 1"):
        DealCard.model_validate(f.deal_card(sources=[]))


def test_card_is_unverified_unless_stated() -> None:
    payload = f.deal_card()
    del payload["human_verified"]
    assert DealCard.model_validate(payload).human_verified is False


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"cash_per_share": "0"}, "greater than 0"),
        ({"consideration": "mixed", "exchange_ratio": "0"}, "greater than 0"),
        ({"target_termination_fee": "-1"}, "greater than or equal to 0"),
        ({"reverse_termination_fee": "-1"}, "greater than or equal to 0"),
        ({"cash_per_share": "45.12345"}, "no more than 4 decimal places"),
    ],
)
def test_amounts_must_be_in_range(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        DealCard.model_validate(f.deal_card(**overrides))


def test_termination_fee_can_be_zero() -> None:
    DealCard.model_validate(f.deal_card(target_termination_fee="0"))


def test_money_is_exact() -> None:
    card = DealCard.model_validate(f.deal_card(cash_per_share="45.10"))
    assert str(card.cash_per_share) == "45.10"


@pytest.mark.parametrize(
    ("consideration", "field"),
    [
        ("cash", "cash_per_share"),
        ("cash", "target_termination_fee"),
        ("cash", "reverse_termination_fee"),
        ("mixed", "exchange_ratio"),
    ],
)
def test_float_amounts_are_rejected(consideration: str, field: str) -> None:
    payload = f.deal_card(consideration=consideration, **{field: 0.5})
    with pytest.raises(ValidationError, match="not a float"):
        DealCard.model_validate(payload)
    with pytest.raises(ValidationError, match="not a float"):
        DealCard.model_validate_json(json.dumps(payload, default=str))


# --- Forecast ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("close", "terminate", "ok"),
    [
        (0.86, 0.14, True),
        (1.0, 0.0, True),
        (0.86, 0.1400005, True),  # just inside the rounding tolerance
        (0.86, 0.1401, False),  # just outside it
        (0.8, 0.1, False),
        (0.7, 0.4, False),
    ],
)
def test_probabilities_must_sum_to_one(close: float, terminate: float, ok: bool) -> None:
    payload = {"close": close, "terminate": terminate}
    if ok:
        OutcomeProbabilities.model_validate(payload)
    else:
        with pytest.raises(ValidationError, match="sum to 1"):
            OutcomeProbabilities.model_validate(payload)


def test_probabilities_must_be_between_zero_and_one() -> None:
    """These sum to 1, so only the range check can reject them."""
    with pytest.raises(ValidationError, match="less than or equal to 1"):
        OutcomeProbabilities.model_validate({"close": 1.2, "terminate": -0.2})


@pytest.mark.parametrize("field", ["claim_id", "statement", "quote"])
def test_blank_claim_text_is_rejected(field: str) -> None:
    with pytest.raises(ValidationError, match="at least"):
        Claim.model_validate(f.claim() | {field: " " * 12})


def test_surrounding_whitespace_is_stripped() -> None:
    claim = Claim.model_validate(f.claim() | {"claim_id": " c1 ", "quote": f"\n{f.QUOTE}  "})
    assert (claim.claim_id, claim.quote) == ("c1", f.QUOTE)


def test_quote_needs_at_least_twelve_characters() -> None:
    Claim.model_validate(f.claim() | {"quote": "x" * 12})
    with pytest.raises(ValidationError, match="at least 12"):
        Claim.model_validate(f.claim() | {"quote": "x" * 11})


def test_forecast_allows_at_most_forty_claims() -> None:
    claims = [f.claim(f"c{n}") for n in range(41)]
    ForecastOutput.model_validate(f.forecast_output(claims=claims[:40]))
    with pytest.raises(ValidationError, match="at most 40"):
        ForecastOutput.model_validate(f.forecast_output(claims=claims))


def test_claim_ids_must_be_unique() -> None:
    with pytest.raises(ValidationError, match="unique"):
        ForecastOutput.model_validate(f.forecast_output(claims=[f.claim("c1"), f.claim("c1")]))


def test_forecast_needs_at_least_one_claim() -> None:
    with pytest.raises(ValidationError, match="at least 1"):
        ForecastOutput.model_validate(f.forecast_output(claims=[]))


def test_forecast_cannot_cite_a_document_it_was_not_shown() -> None:
    output = f.forecast_output(claims=[f.claim("c1", doc_label="never-shown")])
    with pytest.raises(ValidationError, match="not shown"):
        ForecastRecord.model_validate(f.forecast_record(output=output))


def test_expected_close_cannot_precede_as_of() -> None:
    output = f.forecast_output(expected_close="2026-11-30")
    with pytest.raises(ValidationError, match="expected_close"):
        ForecastRecord.model_validate(f.forecast_record(output=output))


def test_expected_close_check_uses_the_eastern_date() -> None:
    """1am UTC on December 2 is still December 1 in New York."""
    output = f.forecast_output(expected_close="2026-12-01")
    as_of = datetime(2026, 12, 2, 1, 0, tzinfo=UTC)
    payload = f.forecast_record(
        output=output, as_of=as_of, started_at=as_of, finished_at=as_of + timedelta(seconds=40)
    )
    ForecastRecord.model_validate(payload)


def test_run_needs_an_experiment_label() -> None:
    payload = f.forecast_record()
    del payload["condition"]
    with pytest.raises(ValidationError, match="condition"):
        ForecastRecord.model_validate(payload)


def test_run_cannot_be_dated_after_it_started() -> None:
    ForecastRecord.model_validate(f.forecast_record(as_of=f.AS_OF, started_at=f.AS_OF))
    with pytest.raises(ValidationError, match="as_of cannot be later"):
        ForecastRecord.model_validate(f.forecast_record(as_of=f.AS_OF + timedelta(seconds=1)))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("condition", "Corrupt Financing"),
        ("temperature", -0.1),
        ("temperature", 2.1),
        ("input_tokens", -1),
        ("output_tokens", -1),
    ],
)
def test_run_settings_must_be_in_range(field: str, value: object) -> None:
    with pytest.raises(ValidationError, match=field):
        ForecastRecord.model_validate(f.forecast_record(**{field: value}))


def test_run_cannot_finish_before_it_starts() -> None:
    payload = f.forecast_record(finished_at=f.AS_OF - timedelta(seconds=1))
    with pytest.raises(ValidationError, match="finished_at"):
        ForecastRecord.model_validate(payload)


def test_forecast_output_schema_is_exportable() -> None:
    schema = ForecastOutput.model_json_schema()
    assert set(schema["required"]) == {"probabilities", "expected_close", "claims", "rationale"}


# --- Checker -------------------------------------------------------------------------


def test_supported_verdict_needs_evidence() -> None:
    with pytest.raises(ValidationError, match="needs evidence"):
        CheckItem.model_validate({"claim_id": "c1", "verdict": "supported"})


@pytest.mark.parametrize("missing", ["evidence_doc_id", "evidence_quote"])
def test_evidence_needs_both_document_and_quote(missing: str) -> None:
    with pytest.raises(ValidationError, match="needs evidence"):
        CheckItem.model_validate(f.check_item("c1") | {missing: None})


def test_claim_cannot_have_two_verdicts() -> None:
    items = [f.check_item("c1"), f.check_item("c1", "not_found")]
    with pytest.raises(ValidationError, match="only one verdict"):
        CheckOutput.model_validate({"items": items})


def test_not_found_verdict_cannot_carry_evidence() -> None:
    payload = f.check_item("c1") | {"verdict": "not_found"}
    with pytest.raises(ValidationError, match="cannot carry evidence"):
        CheckItem.model_validate(payload)


@pytest.mark.parametrize(
    ("selected", "message"),
    [
        (["c1"], r"extra=\['c2'\]"),
        (["c1", "c2", "c3"], r"missing=\['c3'\]"),
        (["c1", "c1", "c2"], "duplicates"),
    ],
    ids=["extra-verdict", "missing-verdict", "duplicate-selection"],
)
def test_checker_returns_one_verdict_per_selected_claim(selected: list[str], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        CheckRecord.model_validate(f.check_record(claims_selected=selected))


def test_checker_cannot_cite_a_document_it_was_not_shown() -> None:
    item = f.check_item("c1") | {"evidence_doc_id": f.doc_id("never-shown")}
    output = {"items": [item, f.check_item("c2", "not_found")]}
    with pytest.raises(ValidationError, match="not shown"):
        CheckRecord.model_validate(f.check_record(output=output))


def test_zero_check_budget_is_allowed() -> None:
    record = CheckRecord.model_validate(f.check_record(claims_selected=[], output={"items": []}))
    assert record.claims_selected == ()


def test_as_of_is_timezone_aware_after_parsing() -> None:
    record = ForecastRecord.model_validate(f.forecast_record(as_of="2026-12-01T21:30:00Z"))
    assert record.as_of == datetime(2026, 12, 1, 21, 30, tzinfo=UTC)
