"""Read experiment prices, enrollment, and dates from requests and active quotes."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from sqlite3 import Row

from fundorflag.tools.requests import Request

_AMOUNT = r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
_DATE = r"(\d{4}-\d{2}-\d{2}|(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2})"
_PER_ARM = re.compile(rf"\$\s*{_AMOUNT}[\s-]*(?:of media\s+)?(?:for\s+)?(?:per|each)[\s-]+arm\b", re.I)
_FEE = re.compile(
    rf"(?:one[- ]time|setup|production|readout setup is)\s*\$\s*{_AMOUNT}\s+(?:setup fee|fee|once)"
    rf"|\$\s*{_AMOUNT}\s*(?:one[- ]time|setup|production|creative)\s+fee", re.I,
)
_START = re.compile(rf"\b(?:slot is|clearance\b[^.!?]*?\bbegins|start(?:s|ing)?(?: on)?)\s+{_DATE}\b", re.I)
_DEADLINE = re.compile(
    rf"\b(?:by(?: the)?|review is on|readout is on|result deadline is)\s+{_DATE}\b"
    rf"|\b{_DATE}\s+(?:result deadline|readout|review date)\b", re.I,
)
_TAIL_DAYS = re.compile(r"\ballow\s+(\d+|[a-z]+)\s+(?:more\s+)?days?\s+after delivery", re.I)
_WORD_DAYS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
_MINIMUM = re.compile(r"\b(?:must book|slot takes|needs)\s+(\d+)", re.I)
_ROSTER = re.compile(r"\b(\d+)\s+(?:available|approved unique users)\s+per arm", re.I)
_PER_DAY = re.compile(r"\b(\d+)\s+(?:assigned\s+)?per arm\s+(?:per day|each day)", re.I)
_NAMED_SLOT = re.compile(
    rf"\b(Standard|Accelerated)\s+costs\s+\${_AMOUNT}\s+total\s*,\s*([^.!?]+)", re.I,
)


@dataclass(frozen=True, slots=True)
class QuoteSlot:
    name: str
    source_id: str
    cost_usd: Decimal
    media_per_arm_usd: Decimal | None = None
    setup_fee_usd: Decimal | None = None
    ad_id: str | None = None
    scope_id: str | None = None
    start_on: date | None = None
    minimum_per_arm: int | None = None
    available_per_arm: int | None = None
    daily_per_arm: int | None = None
    review_days: int | None = None

    @property
    def delivery_days(self) -> int | None:
        if self.minimum_per_arm is None or not self.daily_per_arm:
            return None
        return (self.minimum_per_arm + self.daily_per_arm - 1) // self.daily_per_arm

    @property
    def result_on(self) -> date | None:
        if self.start_on is None or self.delivery_days is None or self.review_days is None:
            return None
        return self.start_on + timedelta(days=self.delivery_days + self.review_days)

    @property
    def fits_sample(self) -> bool | None:
        if self.minimum_per_arm is None or self.available_per_arm is None:
            return None
        return self.available_per_arm >= self.minimum_per_arm


def _money(value: str) -> Decimal:
    return Decimal(value.replace(",", ""))


def _calendar_date(text: str, reference: date) -> date | None:
    if text[:4].isdigit():
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    candidates = []
    for year in (reference.year - 1, reference.year, reference.year + 1):
        try:
            candidates.append(datetime.strptime(f"{text} {year}", "%B %d %Y").date())
        except ValueError:
            continue
    return min(candidates, key=lambda day: abs(day - reference), default=None)


def result_deadline(request: Request) -> date | None:
    match = _DEADLINE.search(request.question)
    if not match:
        return None
    return _calendar_date(next(text for text in match.groups() if text), request.as_of)


def _count(pattern: re.Pattern, text: str) -> int | None:
    found = pattern.search(text)
    return int(found[1]) if found else None


def _fees(text: str) -> Decimal:
    fees = _FEE.search(text)
    return _money(next(value for value in fees.groups() if value)) if fees else Decimal(0)


def _signed_slots(row: Row, request: Request) -> tuple[QuoteSlot, ...]:
    note = row["reason"]
    marker = _START.search(note)
    review = _TAIL_DAYS.search(note)
    if not marker or not review:
        return ()
    raw_days = review[1].casefold()
    review_days = int(raw_days) if raw_days.isdigit() else _WORD_DAYS.get(raw_days)
    binding = {
        "source_id": row["limit_id"], "ad_id": row["ad_id"], "scope_id": row["scope_id"],
        "start_on": _calendar_date(marker[1], request.as_of), "review_days": review_days,
    }
    named = tuple(
        QuoteSlot(label.casefold(), cost_usd=_money(cost), minimum_per_arm=_count(_MINIMUM, desc),
                  available_per_arm=_count(_ROSTER, desc), daily_per_arm=_count(_PER_DAY, desc), **binding)
        for label, cost, desc in _NAMED_SLOT.findall(note)
    )
    if named:
        return named
    media = _PER_ARM.search(note)
    if not media:
        return ()
    per_arm, fee = _money(media[1]), _fees(note)
    return (
        QuoteSlot("signed slot", cost_usd=per_arm * 2 + fee, media_per_arm_usd=per_arm, setup_fee_usd=fee,
                  minimum_per_arm=_count(_MINIMUM, note), available_per_arm=_count(_ROSTER, note),
                  daily_per_arm=_count(_PER_DAY, note), **binding),
    )


def quote_slots(request: Request, limits: tuple[Row, ...]) -> tuple[QuoteSlot, ...]:
    """Use effective signed slots before the question's own per-arm floor."""
    quoted = [
        (row, slots) for row in limits
        if (slots := _signed_slots(row, request))
    ]
    if quoted:
        return max(quoted, key=lambda pair: (
            pair[0]["effective_on"], pair[0]["reported_on"], pair[0]["limit_id"],
        ))[1]
    price = _PER_ARM.search(request.question)
    if not price:
        return ()
    per_arm = _money(price[1])
    fee = _fees(request.question)
    return (QuoteSlot(
        "requested test", request.case_id, per_arm * 2 + fee, media_per_arm_usd=per_arm, setup_fee_usd=fee,
    ),)
