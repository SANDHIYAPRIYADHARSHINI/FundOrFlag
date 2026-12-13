"""Use a fixed routing-audit cohort when the request explicitly authorizes its bound."""

import re
from dataclasses import dataclass
from decimal import Decimal
from math import floor
from sqlite3 import Row

from fundorflag.features.languages import copy_language
from fundorflag.tools import CaseTools

_NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_COUNTS = re.compile(
    r"covers a fixed (\d+)-checkout cohort:\s*(\d+) have been adjudicated and "
    + rf"(\d+|{'|'.join(_NUMBER_WORDS)}) (?:are|is|remain|remains) unresolved",
    re.IGNORECASE,
)
_MISROUTES = re.compile(r"handoff records (\d+) misroutes? among the (\d+) adjudicated checkouts", re.IGNORECASE)
_RULE = re.compile(r"require the spanish variant.s worst-case rate to be at or below the (\d+(?:\.\d+)?)% limit",
                   re.IGNORECASE)
_INVARIANT = re.compile(r"each unresolved checkout can add at most one misroute and that the denominator stays (\d+)",
                        re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SecondaryAudit:
    delivery_id: str
    report_id: str
    cohort_size: int
    adjudicated: int
    unresolved: int
    observed_misroutes: int
    allowed_total: int

    @property
    def max_misroutes(self) -> int:
        return self.observed_misroutes + self.unresolved

    @property
    def max_additional_misroutes(self) -> int:
        return max(0, self.allowed_total - self.observed_misroutes)

    @property
    def best_rate_pct(self) -> Decimal:
        return Decimal(self.observed_misroutes * 100) / self.cohort_size

    @property
    def worst_rate_pct(self) -> Decimal:
        return Decimal(self.max_misroutes * 100) / self.cohort_size

    @property
    def passes(self) -> bool:
        return self.max_misroutes <= self.allowed_total


def routing_audit(
    tools: CaseTools,
    deliveries: list[Row],
    reports: dict[str, Row],
) -> SecondaryAudit | None:
    """Match the request handoff to its one visible Spanish delivery and pending report."""
    request = tools.request
    if request.secondary_metric != "live_mode_misrouting_rate" or request.secondary_operator != "<=":
        return None
    rule = _RULE.search(request.question)
    if rule is None or Decimal(rule[1]) != request.secondary_limit_pct or len(deliveries) != 1:
        return None
    counts = _COUNTS.search(request.question)
    handoff = _MISROUTES.search(request.question)
    invariant = _INVARIANT.search(request.question)
    if not (counts and handoff and invariant):
        return None
    total, reviewed = map(int, counts.groups()[:2])
    amount = counts[3].casefold()
    unresolved = int(amount) if amount.isdecimal() else _NUMBER_WORDS.index(amount)
    observed, stated_reviewed = map(int, handoff.groups())
    if not (total > 0 and 0 < reviewed <= total and observed <= reviewed == stated_reviewed
            and reviewed + unresolved == total == int(invariant[1])):
        return None

    delivery, = deliveries
    id_ = delivery["delivery_id"]
    report = reports.get(id_)
    if report is None or report["reported_on"] > request.as_of.isoformat():
        return None
    if report["denominator"] != total or report["numerator"] is not None or not report["settles_on"]:
        return None
    scopes = {s["scope_id"] for s in tools.scope().client_scopes
              if s["eligible"] and (s["language"] or "").split("-")[0].casefold() == "es"}
    matches = [
        row["delivery_id"] for row in tools.deliveries()
        if row["ad_source"] == "campaign" and row["scope_id"] in scopes
        and row["delivery_id"] in reports and reports[row["delivery_id"]]["denominator"] == total
        and copy_language(tools.creative_inspect(row["ad_id"]).ad["ad_copy"]) == "es"
    ]
    if matches != [id_]:
        return None
    allowed_total = min(total, floor(request.secondary_limit_pct * total / 100))
    return SecondaryAudit(id_, report["report_id"], total, reviewed, unresolved, observed, allowed_total)
