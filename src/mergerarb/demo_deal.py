"""A made-up deal for the demo and the tests: its documents, prices and deal cards."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from mergerarb.schemas import (
    EASTERN,
    ApprovalStatus,
    Consideration,
    DealCard,
    RequiredApproval,
)
from mergerarb.store import SnapshotStore
from mergerarb.tools import PRICE_FORM

DEAL_ID = "acme-globex-2026"


def _at(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=EASTERN)


BEFORE = _at(4, 15, 17)
"""After the second request was filed, but before this system received it."""
AFTER = _at(4, 17, 17)

AGREEMENT = """\
FICTIONAL DOCUMENT. Acme Corp and Globex Holdings have signed a merger agreement.

Each share of Acme will be converted into the right to receive $45.00 in cash.

Globex has obtained committed debt financing from its lenders. The merger is not
subject to a financing condition.

Closing requires approval by Acme shareholders and the end of the antitrust
waiting period. The outside date is December 2, 2026.

Acme would owe a termination fee of $120,000,000, and Globex a reverse
termination fee of $240,000,000.

The parties expect to close in the second quarter of 2026."""

PROXY = """\
FICTIONAL DOCUMENT. Acme shareholders will vote on the merger on May 5, 2026.

The Acme board unanimously recommends a vote for the merger."""

SECOND_REQUEST = """\
FICTIONAL DOCUMENT. On April 15, 2026, Acme and Globex each received a request
for additional information from the Federal Trade Commission.

The parties now expect to close in the fourth quarter of 2026. They have
extended the outside date to March 2, 2027."""

PRICES = [
    ("2026-02-27", "31.20"),
    ("2026-03-02", "43.60"),
    ("2026-04-14", "44.10"),
    ("2026-04-15", "44.15"),
    ("2026-04-16", "42.60"),
]


def load_deal(store: SnapshotStore) -> None:
    """Save the made-up documents, prices and deal cards."""

    def save(text: str, form_type: str, filed_at: datetime, received_at: datetime) -> str:
        url = f"https://example.com/{form_type}/{filed_at.date()}"
        return store.add_document(
            DEAL_ID,
            text,
            form_type=form_type,
            source_url=url,
            filed_at=filed_at,
            received_at=received_at,
        ).doc_id

    agreement = save(AGREEMENT, "8-K", _at(3, 2, 8, 5), _at(3, 2, 8, 10))
    save(PROXY, "DEFM14A", _at(4, 3, 9), _at(4, 3, 9, 5))
    second_request = save(SECOND_REQUEST, "8-K", _at(4, 15, 16, 5), _at(4, 15, 18))
    for days, received_at in ((3, _at(4, 14, 16, 30)), (5, _at(4, 16, 16, 30))):
        rows = [{"on": on, "close": close} for on, close in PRICES[:days]]
        save(json.dumps(rows), PRICE_FORM, received_at, received_at)

    first_card = DealCard(
        deal_id=DEAL_ID,
        target_name="Acme Corp",
        target_cik="0000000001",
        target_ticker="ACME",
        acquirer_name="Globex Holdings",
        announced_on=date(2026, 3, 2),
        consideration=Consideration.CASH,
        cash_per_share=Decimal("45.00"),
        target_termination_fee=Decimal(120_000_000),
        reverse_termination_fee=Decimal(240_000_000),
        outside_date=date(2026, 12, 2),
        approvals=(RequiredApproval(authority="HSR", status=ApprovalStatus.PENDING),),
        financing_condition=False,
        shareholder_vote_required=True,
        sources=(agreement,),
        as_of=_at(3, 2, 9),
        human_verified=True,
    )
    store.add_deal_card(first_card)
    changes = {
        "outside_date": date(2027, 3, 2),
        "sources": (agreement, second_request),
        "as_of": _at(4, 15, 18, 30),
    }
    # model_copy(update=...) would skip validation, so build the new card in full.
    store.add_deal_card(DealCard.model_validate(first_card.model_dump() | changes))
