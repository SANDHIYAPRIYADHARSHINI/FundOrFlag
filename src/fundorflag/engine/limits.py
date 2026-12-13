"""Read dated shared placement budgets stated in the request."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fundorflag.tools.requests import Request

_GROUP = re.compile(r"\bshared cap covers (ad_\d+) and (ad_\d+) together\b", re.IGNORECASE)
_REVISION = re.compile(
    r"\bshared cap published and effective on (\d{4}-\d{2}-\d{2}) (?:is|was) "
    r"\$([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)(?![\d,])",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class SharedAdCap:
    ad_ids: tuple[str, str]
    amount_usd: Decimal | None
    effective_on: date | None


def request_shared_ad_cap(request: Request) -> SharedAdCap | None:
    """Return the latest effective shared cap, or an unresolved declared cap."""
    group = _GROUP.search(request.question)
    if group is None:
        return None

    first, second = group.groups()
    ad_ids = (first.lower(), second.lower())
    revisions = [
        (date.fromisoformat(day), Decimal(amount.replace(",", "")))
        for day, amount in _REVISION.findall(request.question)
    ]
    available = [(day, amount) for day, amount in revisions if day <= request.as_of]
    if not available:
        return SharedAdCap(ad_ids, None, None)

    effective_on = max(day for day, _ in available)
    amount = min(amount for day, amount in available if day == effective_on)
    return SharedAdCap(ad_ids, amount, effective_on)
