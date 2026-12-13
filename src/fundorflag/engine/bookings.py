"""Single-block rollout decisions from effective signed booking quotes."""

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from math import floor

from fundorflag.tools import CaseTools
from fundorflag.tools.requests import Request

from .limits import request_shared_ad_cap
from .models import Candidate, ZERO

_SIGNED_PRICE = re.compile(
    r"\bsigned indivisible booking for the next flight:\s*\$([0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?)\s+total\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class WholeBooking:
    key: tuple[str, str]
    quote_id: str
    price_usd: Decimal
    delivery_id: str | None
    projected_outcomes: int | None
    blockers: tuple[str, ...]


def requires_whole_booking(request: Request) -> bool:
    return "book at most one complete block" in request.question.casefold()


def booking_options(tools: CaseTools, candidates: tuple[Candidate, ...]) -> tuple[WholeBooking, ...] | None:
    """Forecast each signed block using spend and outcomes from its own delivery."""
    request = tools.request
    if not requires_whole_booking(request):
        return None

    by_key = {candidate.key: candidate for candidate in candidates}
    deliveries = defaultdict(list)
    for row in tools.deliveries():
        if row["ad_source"] == "campaign":
            deliveries[row["ad_id"], row["scope_id"]].append(row["delivery_id"])
    shared_cap = request_shared_ad_cap(request)
    options = []
    for limit in tools.scope().active_ad_limits:
        quote = _SIGNED_PRICE.search(dict(limit).get("reason") or "")
        key = limit["ad_id"], limit["scope_id"]
        if quote is None or key not in by_key:
            continue

        candidate = by_key[key]
        price = Decimal(quote[1].replace(",", ""))
        cohort = deliveries[key]
        delivery_id = cohort[0] if len(cohort) == 1 else None
        blockers = list(candidate.blockers)
        if price <= ZERO:
            blockers.append("invalid_booking_price")
        if price > request.budget_usd:
            blockers.append("booking_over_budget")
        if candidate.spend_ceiling_usd is not None and price > candidate.spend_ceiling_usd:
            blockers.append("booking_over_placement_cap")
        if shared_cap is not None and key[0] in shared_cap.ad_ids and price > (shared_cap.amount_usd or ZERO):
            blockers.append("booking_over_shared_cap")

        projected = None
        if delivery_id is None:
            blockers.append("booking_delivery_unverified")
        elif (
            candidate.primary.status == "confirmed"
            and candidate.qualifying_outcomes is not None
            and candidate.settled_spend_usd > ZERO
            and price > ZERO
        ):
            projected = floor(Fraction(price) * candidate.qualifying_outcomes / Fraction(candidate.settled_spend_usd))
            if projected == 0:
                blockers.append("no_projected_booking_outcomes")

        options.append(WholeBooking(key, limit["limit_id"], price, delivery_id, projected, tuple(blockers)))
    return tuple(sorted(options, key=lambda option: option.key))


def choose_booking(options: tuple[WholeBooking, ...]) -> WholeBooking | None:
    """Choose greatest projected qualifying count, then the cheaper equal-yield block."""
    return min(
        (option for option in options if not option.blockers and option.projected_outcomes is not None),
        key=lambda option: (-option.projected_outcomes, option.price_usd, option.key),
        default=None,
    )
