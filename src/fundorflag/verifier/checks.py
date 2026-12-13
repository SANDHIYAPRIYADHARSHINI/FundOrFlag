"""Validate decision plans against independently retrieved case evidence."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from fundorflag.engine import Plan, build_plan
from fundorflag.engine.bookings import booking_options, choose_booking
from fundorflag.engine.limits import request_shared_ad_cap
from fundorflag.engine.metrics import build_candidates, meets_secondary_limit
from fundorflag.engine.models import ZERO
from fundorflag.features.creative_evidence import media_evidence_ids
from fundorflag.tools import CaseTools


@dataclass(frozen=True, slots=True)
class Violation:
    code: str
    detail: str


@dataclass(frozen=True, slots=True)
class VerifiedPlan:
    plan: Plan
    initial_violations: tuple[Violation, ...] = ()

    @property
    def repaired(self) -> bool:
        return bool(self.initial_violations)


class InvalidPlan(ValueError):
    def __init__(self, violations: tuple[Violation, ...]):
        self.violations = violations
        super().__init__("; ".join(f"{v.code}: {v.detail}" for v in violations))


def _evidence_ids(tools: CaseTools, creative_ad_ids: set[str]) -> set[str]:
    request = tools.request
    cutoff = request.as_of.isoformat()
    scope = tools.scope()
    known = {request.case_id, request.campaign_id}
    known.update(row["scope_id"] for row in scope.client_scopes + scope.peer_scopes)
    for row in scope.active_ad_limits:
        if max(row["effective_on"], row["reported_on"]) <= cutoff:
            known.update((row["limit_id"], row["ad_id"]))
    for row in tools.deliveries():
        if row["delivery_date"] <= cutoff:
            known.update((row["delivery_id"], row["ad_id"]))
    for records, key in (
        (tools.outcomes(), "report_id"),
        (tools.secondary(), "report_id"),
        (tools.ab_tests(), "comparison_id"),
        (tools.video_segments(), "segment_report_id"),
    ):
        known.update(row[key] for row in records if row["reported_on"] <= cutoff)
    return known | media_evidence_ids(tools, creative_ad_ids)


def _is_currency(amount: Decimal) -> bool:
    return (
        isinstance(amount, Decimal)
        and amount.is_finite()
        and 100 % amount.as_integer_ratio()[1] == 0
    )


def verify_plan(tools: CaseTools, plan: Plan) -> tuple[Violation, ...]:
    """Check a plan and return all violations without mutating it."""
    request = tools.request
    candidates = build_candidates(tools)
    by_key = {candidate.key: candidate for candidate in candidates}
    scope_caps = {c.scope_id: c.scope_cap_usd for c in candidates if c.scope_cap_usd is not None}
    violations = []
    if plan.case_id != request.case_id:
        violations.append(Violation("case_id", "The plan belongs to a different request."))
    if plan.candidates != candidates:
        violations.append(Violation("candidate_metrics", "Plan metrics differ from the retrieved evidence."))

    options = booking_options(tools, candidates)
    if options is not None:
        eligible_quotes = {option.key: option for option in options if not option.blockers}
        best = choose_booking(options)
        if len(plan.allocations) > 1 or any(
            line.key not in eligible_quotes or line.amount_usd != eligible_quotes[line.key].price_usd
            for line in plan.allocations
        ):
            violations.append(Violation(
                "indivisible_booking", "Book at most one eligible placement at its full signed block price.",
            ))
        elif best is not None and (
            not plan.allocations
            or eligible_quotes[plan.allocations[0].key].projected_outcomes < best.projected_outcomes
        ):
            violations.append(Violation(
                "weaker_whole_booking", "An eligible whole block supports more projected qualifying outcomes.",
            ))

    spent = ZERO
    scope_spend = defaultdict(lambda: ZERO)
    shared_cap = request_shared_ad_cap(request)
    shared_spend = ZERO
    placements = Counter()
    projected_reviews = Fraction()
    projected_secondary = Fraction()
    for allocation in plan.allocations:
        label = f"{allocation.ad_id} in {allocation.scope_id}"
        placements[allocation.key] += 1
        amount = allocation.amount_usd
        if not _is_currency(amount) or amount <= ZERO:
            violations.append(Violation("invalid_allocation", label))
            continue
        spent += amount
        scope_spend[allocation.scope_id] += amount
        if shared_cap is not None and allocation.ad_id in shared_cap.ad_ids:
            shared_spend += amount
        candidate = by_key.get(allocation.key)
        if candidate is None:
            violations.append(Violation("unknown_placement", label))
            continue
        for blocker in candidate.blockers:
            violations.append(Violation(blocker, label))
        if candidate.ad_cap_usd is not None and amount > candidate.ad_cap_usd:
            violations.append(Violation("ad_spend_cap", label))
        capacity = candidate.capacity_limit
        if capacity is not None and (
            not candidate.qualifying_outcomes
            or Fraction(amount) * candidate.qualifying_outcomes
            > Fraction(candidate.settled_spend_usd) * capacity
        ):
            violations.append(Violation("remaining_capacity", label))
        if candidate.meets_secondary_limit is True and candidate.settled_spend_usd > ZERO:
            scale = Fraction(amount) / Fraction(candidate.settled_spend_usd)
            if (audit := candidate.secondary_audit) is not None:
                projected_reviews += scale * audit.cohort_size
                projected_secondary += scale * audit.max_misroutes
            else:
                projected_reviews += scale * candidate.secondary_denominator
                projected_secondary += scale * candidate.secondary_numerator

    for key, occurrences in placements.items():
        if occurrences > 1:
            violations.append(Violation("duplicate_placement", f"{key[0]} in {key[1]}"))
    for scope_id, amount in scope_spend.items():
        if scope_id in scope_caps and amount > scope_caps[scope_id]:
            violations.append(Violation("scope_spend_cap", scope_id))

    if shared_cap is not None and shared_spend > (shared_cap.amount_usd or ZERO):
        ids = " and ".join(shared_cap.ad_ids)
        if shared_cap.amount_usd is None:
            detail = f"{ids} receive USD {shared_spend} without an effective shared cap at cutoff."
        else:
            detail = (
                f"{ids} receive USD {shared_spend} against their USD {shared_cap.amount_usd} "
                f"shared cap effective {shared_cap.effective_on}."
            )
        violations.append(Violation("request_shared_cap", detail))

    if projected_reviews and not meets_secondary_limit(
        request.secondary_operator, projected_secondary * 100,
        projected_reviews * Fraction(request.secondary_limit_pct)
    ):
        violations.append(Violation("plan_secondary_limit", "Projected review counts miss the case limit."))

    unallocated = plan.unallocated_budget_usd
    if not _is_currency(unallocated) or unallocated < ZERO or spent + unallocated != request.budget_usd:
        violations.append(Violation("budget_balance", "Spend and unallocated budget must sum to the request budget."))

    required = {request.case_id}
    for candidate in candidates:
        required.update(candidate.evidence_ids)
    cited = set(plan.evidence_ids)
    creative_ad_ids = {candidate.ad_id for candidate in candidates if candidate.creative_clearance}
    for source_id in sorted(cited - _evidence_ids(tools, creative_ad_ids)):
        violations.append(Violation("invalid_evidence_ref", source_id))
    for source_id in sorted(required - cited):
        violations.append(Violation("missing_evidence_ref", source_id))
    return tuple(violations)


def verify_or_repair(tools: CaseTools, proposed: Plan | None = None) -> VerifiedPlan:
    """Make at most one deterministic repair, then verify the whole plan again."""
    plan = build_plan(tools) if proposed is None else proposed
    violations = verify_plan(tools, plan)
    if not violations:
        return VerifiedPlan(plan)

    repaired = build_plan(tools)
    remaining = verify_plan(tools, repaired)
    if remaining:
        raise InvalidPlan(remaining)
    return VerifiedPlan(repaired, violations)
