"""Decision records shared by the allocator, verifier, and output writer."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from fundorflag.features.creative_evidence import Clearance

from .secondary_audit import SecondaryAudit

MetricStatus = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
ZERO = Decimal(0)
CENT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Metric:
    name: str
    value: Decimal | int | None
    unit: str
    status: MetricStatus


@dataclass(frozen=True, slots=True)
class Candidate:
    ad_id: str
    scope_id: str
    eligible: bool
    primary: Metric
    secondary: Metric
    meets_secondary_limit: bool | None
    settled_spend_usd: Decimal
    qualifying_outcomes: int | None
    secondary_numerator: int | None
    secondary_denominator: int | None
    scope_cap_usd: Decimal | None
    ad_cap_usd: Decimal | None
    capacity_limit: int | None
    spend_ceiling_usd: Decimal | None
    score: Decimal | None
    expected_settlement_dates: tuple[date, ...]
    evidence_ids: tuple[str, ...]
    creative_clearance: Clearance | None = None
    secondary_audit: SecondaryAudit | None = None

    @property
    def key(self) -> tuple[str, str]:
        return self.ad_id, self.scope_id

    @property
    def blockers(self) -> tuple[str, ...]:
        blockers = []
        if not self.eligible:
            blockers.append("ineligible_scope")
        if self.creative_clearance is not None and not self.creative_clearance.approved:
            blockers.append("creative_clearance_unverified")
        if self.scope_cap_usd == ZERO:
            blockers.append("scope_cap_exhausted")
        if self.ad_cap_usd == ZERO or self.capacity_limit == 0:
            blockers.append("ad_cap_exhausted")
        if self.spend_ceiling_usd == ZERO and not blockers:
            blockers.append("no_spend_room")
        if self.primary.status != "confirmed" or not self.qualifying_outcomes or self.settled_spend_usd <= ZERO:
            blockers.append("insufficient_primary_evidence")
        if self.meets_secondary_limit is not True:
            blockers.append(
                "secondary_limit_failed" if self.meets_secondary_limit is False else "secondary_limit_unverified"
            )
        if self.score is not None and self.score <= ZERO:
            blockers.append("nonpositive_conservative_return")
        return tuple(blockers)


@dataclass(frozen=True, slots=True)
class Allocation:
    ad_id: str
    scope_id: str
    amount_usd: Decimal

    @property
    def key(self) -> tuple[str, str]:
        return self.ad_id, self.scope_id


@dataclass(frozen=True, slots=True)
class Plan:
    case_id: str
    allocations: tuple[Allocation, ...]
    unallocated_budget_usd: Decimal
    candidates: tuple[Candidate, ...]
    evidence_ids: tuple[str, ...]
