"""Data contracts shared by the pipeline, the agents and the experiment.

There are two kinds of model here:

* Agent outputs (ForecastOutput, CheckOutput) are what an LLM returns. They hold
  only the fields the model is allowed to decide.
* Records (ForecastRecord, CheckRecord) are what the harness stores. They wrap an
  agent output with facts the harness controls: the as-of time, the exact model,
  the prompt version, which documents the agent saw, and token counts. A model
  can never set its own as-of time or cite a document it was not shown.

Every model is immutable, rejects unknown fields and requires timezone-aware
datetimes. Money is Decimal, never float.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

logger = logging.getLogger(__name__)

PROBABILITY_TOLERANCE = 1e-6
EASTERN = ZoneInfo("America/New_York")


def _reject_float(value: object) -> object:
    """Runs before Pydantic converts the value, while a float is still visible."""
    if isinstance(value, float):
        raise ValueError('write the amount as a string such as "45.10", not a float')
    return value


ExactDecimal = Annotated[Decimal, BeforeValidator(_reject_float)]

DocId = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
"""Content hash of a stored document, so every run points to exact bytes."""

Cik = Annotated[str, Field(pattern=r"^\d{10}$")]
AccessionNumber = Annotated[str, Field(pattern=r"^\d{10}-\d{2}-\d{6}$")]
DealId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{2,63}$")]
Ticker = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,9}$")]
ClaimId = Annotated[str, Field(min_length=1, max_length=16)]
Quote = Annotated[str, Field(min_length=12, max_length=1000)]
ShortText = Annotated[str, Field(min_length=1, max_length=200)]
Probability = Annotated[float, Field(ge=0.0, le=1.0)]
PositiveMoney = Annotated[ExactDecimal, Field(gt=0, max_digits=14, decimal_places=4)]
NonNegativeMoney = Annotated[ExactDecimal, Field(ge=0, max_digits=14, decimal_places=4)]
ExchangeRatio = Annotated[ExactDecimal, Field(gt=0, max_digits=12, decimal_places=6)]
TokenCount = Annotated[int, Field(ge=0)]


def _eastern_date(moment: datetime) -> date:
    """The calendar date in New York, the clock that US deal dates follow."""
    return moment.astimezone(EASTERN).date()


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


class _Label(StrEnum):
    """A fixed list of labels that forgives formatting but not meaning.

    "Financing" and "shareholder vote" are accepted as financing and
    shareholder_vote. A different word, such as "funding", is still rejected.
    """

    @classmethod
    def _missing_(cls, value: object) -> Self | None:
        """Called by Python only when value is not an exact match."""
        if not isinstance(value, str):
            return None
        cleaned = "_".join(value.lower().replace("-", " ").replace("_", " ").split())
        for member in cls:
            if member.value == cleaned:
                logger.info("normalized %s label %r to %r", cls.__name__, value, cleaned)
                return member
        return None


class FactType(_Label):
    PRICE_TERMS = "price_terms"
    FINANCING = "financing"
    ANTITRUST = "antitrust"
    OTHER_REGULATORY = "other_regulatory"
    SHAREHOLDER_VOTE = "shareholder_vote"
    TERMINATION_FEE = "termination_fee"
    OUTSIDE_DATE = "outside_date"
    LITIGATION = "litigation"
    OTHER = "other"


class Consideration(_Label):
    CASH = "cash"
    STOCK = "stock"
    MIXED = "mixed"


class ApprovalStatus(_Label):
    PENDING = "pending"
    CLEARED = "cleared"
    CHALLENGED = "challenged"


class Verdict(_Label):
    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    OUTDATED = "outdated"
    NOT_FOUND = "not_found"


# --- Source documents and deal terms ---------------------------------------------


class DocumentRef(_Frozen):
    """A stored source document.

    Replays use received_at, not filed_at: what matters is when this system
    could first have known about the document.
    """

    doc_id: DocId
    form_type: Annotated[str, Field(min_length=1, max_length=32)]
    accession_number: AccessionNumber | None = None
    source_url: Annotated[str, Field(min_length=1)]
    filed_at: AwareDatetime
    received_at: AwareDatetime

    @model_validator(mode="after")
    def _received_not_before_filed(self) -> Self:
        if self.received_at < self.filed_at:
            raise ValueError("received_at cannot be earlier than filed_at")
        return self

    def visible_at(self, as_of: datetime) -> bool:
        """Whether a run at as_of may see this document."""
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        return self.received_at <= as_of


class RequiredApproval(_Frozen):
    authority: ShortText
    status: ApprovalStatus


class DealCard(_Frozen):
    """Key terms of one deal as known at as_of, checked by hand before use."""

    deal_id: DealId
    target_name: ShortText
    target_cik: Cik
    target_ticker: Ticker
    acquirer_name: ShortText
    acquirer_cik: Cik | None = None
    announced_on: date
    consideration: Consideration
    cash_per_share: PositiveMoney | None = None
    exchange_ratio: ExchangeRatio | None = None
    target_termination_fee: NonNegativeMoney | None = None
    reverse_termination_fee: NonNegativeMoney | None = None
    outside_date: date
    approvals: tuple[RequiredApproval, ...] = ()
    financing_condition: bool
    shareholder_vote_required: bool
    sources: Annotated[tuple[DocId, ...], Field(min_length=1)]
    as_of: AwareDatetime
    human_verified: bool = False

    @model_validator(mode="after")
    def _consistent_terms(self) -> Self:
        has_cash = self.consideration in (Consideration.CASH, Consideration.MIXED)
        has_stock = self.consideration in (Consideration.STOCK, Consideration.MIXED)
        if has_cash != (self.cash_per_share is not None):
            raise ValueError(f"{self.consideration} deal: cash_per_share is missing or extra")
        if has_stock != (self.exchange_ratio is not None):
            raise ValueError(f"{self.consideration} deal: exchange_ratio is missing or extra")
        if self.outside_date <= self.announced_on:
            raise ValueError("outside_date must be after announced_on")
        if _eastern_date(self.as_of) < self.announced_on:
            raise ValueError("as_of cannot be before the deal was announced")
        return self


# --- Tools: what a model may ask for, and what it gets back -------------------------


class NoArguments(_Frozen):
    """For tools that take none. A model that passes as_of gets an error."""


class ReadSectionArguments(_Frozen):
    doc_id: DocId
    section: Annotated[int, Field(ge=1)] = 1


class DocumentSection(_Frozen):
    doc_id: DocId
    section: int
    total_sections: int
    text: str


class PricePoint(_Frozen):
    on: date
    close: PositiveMoney


class PriceHistory(_Frozen):
    """Closing prices from the latest price file received."""

    doc_id: DocId
    prices: Annotated[tuple[PricePoint, ...], Field(min_length=1)]


# --- Forecaster ---------------------------------------------------------------------


class Claim(_Frozen):
    """One fact a forecast depends on, tied to an exact quote in a stored document."""

    claim_id: ClaimId
    fact_type: FactType
    statement: Annotated[str, Field(min_length=1, max_length=500)]
    doc_id: DocId
    quote: Quote


class OutcomeProbabilities(_Frozen):
    """How the deal ends: it either closes or terminates.

    A deal that closes on changed terms counts as closed.
    """

    close: Probability
    terminate: Probability

    @model_validator(mode="after")
    def _sums_to_one(self) -> Self:
        total = self.close + self.terminate
        if abs(total - 1.0) > PROBABILITY_TOLERANCE:
            raise ValueError(f"probabilities must sum to 1, got {total:.6f}")
        return self


class ForecastOutput(_Frozen):
    """What the forecaster agent returns."""

    probabilities: OutcomeProbabilities
    expected_close: date | None
    claims: Annotated[tuple[Claim, ...], Field(min_length=1, max_length=40)]
    rationale: Annotated[str, Field(max_length=4000)]

    @model_validator(mode="after")
    def _unique_claim_ids(self) -> Self:
        ids = [c.claim_id for c in self.claims]
        if len(ids) != len(set(ids)):
            raise ValueError("claim_id values must be unique")
        return self


# --- Checker ------------------------------------------------------------------------


class CheckItem(_Frozen):
    """The checker's verdict on one claim.

    Every verdict except not_found must point to the evidence behind it.
    """

    claim_id: ClaimId
    verdict: Verdict
    evidence_doc_id: DocId | None = None
    evidence_quote: Quote | None = None
    note: Annotated[str, Field(max_length=500)] = ""

    @model_validator(mode="after")
    def _evidence_matches_verdict(self) -> Self:
        has_evidence = (self.evidence_doc_id is not None, self.evidence_quote is not None)
        if self.verdict is Verdict.NOT_FOUND:
            if any(has_evidence):
                raise ValueError("a not_found verdict cannot carry evidence")
        elif not all(has_evidence):
            raise ValueError(f"a {self.verdict} verdict needs evidence_doc_id and evidence_quote")
        return self


class CheckOutput(_Frozen):
    """What the checker agent returns."""

    items: tuple[CheckItem, ...]

    @model_validator(mode="after")
    def _unique_claim_ids(self) -> Self:
        ids = [i.claim_id for i in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("each claim can have only one verdict")
        return self


# --- Run records (written by the harness, never by a model) -------------------------


class _RunRecord(_Frozen):
    run_id: Annotated[str, Field(min_length=1, max_length=64)]
    deal_id: DealId
    as_of: AwareDatetime
    condition: Annotated[str, Field(pattern=r"^[a-z0-9_:\-]{1,64}$")]
    """Experiment label, such as clean, placebo or corrupt:financing:false."""
    model_id: ShortText
    """Exact model name the provider reported for this response, not an alias."""
    prompt_version: ShortText
    temperature: Annotated[float, Field(ge=0.0, le=2.0)]
    documents_seen: tuple[DocId, ...]
    input_tokens: TokenCount
    output_tokens: TokenCount
    started_at: AwareDatetime
    finished_at: AwareDatetime

    @model_validator(mode="after")
    def _times_in_order(self) -> Self:
        if self.as_of > self.started_at:
            raise ValueError("as_of cannot be later than started_at")
        if self.finished_at < self.started_at:
            raise ValueError("finished_at cannot be earlier than started_at")
        return self


class ForecastRecord(_RunRecord):
    output: ForecastOutput

    @model_validator(mode="after")
    def _claims_cite_seen_documents(self) -> Self:
        seen = set(self.documents_seen)
        unseen = sorted({c.doc_id for c in self.output.claims} - seen)
        if unseen:
            raise ValueError(f"claims cite documents the agent was not shown: {unseen}")
        expected = self.output.expected_close
        if expected is not None and expected < _eastern_date(self.as_of):
            raise ValueError("expected_close cannot be before as_of")
        return self


class CheckRecord(_RunRecord):
    forecast_run_id: Annotated[str, Field(min_length=1, max_length=64)]
    claims_selected: tuple[ClaimId, ...]
    """Claims the checking policy chose to verify; its length is the budget used."""
    output: CheckOutput

    @model_validator(mode="after")
    def _one_verdict_per_selected_claim(self) -> Self:
        selected = list(self.claims_selected)
        if len(selected) != len(set(selected)):
            raise ValueError("claims_selected contains duplicates")
        answered = {i.claim_id for i in self.output.items}
        if answered != set(selected):
            missing = sorted(set(selected) - answered)
            extra = sorted(answered - set(selected))
            raise ValueError(f"verdicts do not match selection: missing={missing} extra={extra}")
        cited = {i.evidence_doc_id for i in self.output.items if i.evidence_doc_id}
        unseen = sorted(cited - set(self.documents_seen))
        if unseen:
            raise ValueError(f"evidence cites documents the checker was not shown: {unseen}")
        return self
