"""Explain the remaining budget using the verified plan and cutoff-visible evidence."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_DOWN

from fundorflag.engine.bookings import WholeBooking
from fundorflag.engine.limits import request_shared_ad_cap
from fundorflag.engine.models import CENT, ZERO, Candidate, Plan
from fundorflag.tools import CaseTools

_ACTIONS = {
    "ineligible_scope": "needs client approval for this audience and placement",
    "creative_clearance_unverified": "needs a signed clearance for the approved cue in the served creative",
    "insufficient_primary_evidence": "needs settled qualifying outcomes and their matched spend",
    "secondary_limit_failed": "needs a settled review within the secondary limit",
    "secondary_limit_unverified": "needs a complete secondary review within the limit",
    "nonpositive_conservative_return": "needs evidence of positive conservative net contribution",
    "ad_cap_exhausted": "needs an effective update to the ad limit",
    "scope_cap_exhausted": "needs a higher effective scope cap",
    "no_spend_room": "needs verified spend room for this placement",
    "invalid_booking_price": "needs a valid signed full-block quote",
    "booking_over_budget": "needs a lower signed block price within the approved budget",
    "booking_over_placement_cap": "needs a full-block quote within effective placement limits",
    "booking_over_shared_cap": "needs a full-block quote within the effective shared cap",
    "booking_delivery_unverified": "needs a matched historical delivery for the signed block",
    "no_projected_booking_outcomes": "needs a positive projected qualifying count from settled evidence",
}


@dataclass(frozen=True, slots=True)
class BudgetHold:
    reason: str
    detail: str
    source_ids: tuple[str, ...]
    ad_id: str | None = None
    scope_id: str | None = None
    expected_on: date | None = None

    def trace(self) -> dict:
        return {
            "reason": self.reason, "detail": self.detail, "source_ids": list(self.source_ids),
            "ad_id": self.ad_id, "scope_id": self.scope_id,
            "expected_on": self.expected_on.isoformat() if self.expected_on else None,
        }


@dataclass(frozen=True, slots=True)
class BudgetReview:
    balance: Decimal
    holds: tuple[BudgetHold, ...]

    def rationale(self) -> str:
        # Keep one dated evidence action visible when several cap messages precede it.
        highlighted = list(self.holds[:3])
        dated = next((hold for hold in self.holds if hold.expected_on), None)
        if dated is not None and dated not in highlighted:
            highlighted[-1] = dated
        return " ".join((
            f"Leave USD {self.balance:.2f} unallocated.",
            *(hold.detail for hold in highlighted),
        ))

    def trace(self) -> dict:
        return {
            "unallocated_budget_usd": f"{self.balance:.2f}",
            "holds": [hold.trace() for hold in self.holds],
        }


def _status_action(tools: CaseTools, candidate: Candidate, blocker: str) -> str:
    request = tools.request
    if blocker == "insufficient_primary_evidence" and candidate.qualifying_outcomes == 0:
        return f"has zero recorded {request.success_event.replace('_', ' ')} and needs positive settled qualifying outcomes"
    if blocker == "secondary_limit_failed":
        if (audit := candidate.secondary_audit) is not None:
            return (
                f"has a worst-case {audit.worst_rate_pct:g}% routing rate and needs a signed audit "
                f"bounding the cohort to at most {audit.allowed_total} total misroutes"
            )
        return (
            f"has {candidate.secondary_numerator}/{candidate.secondary_denominator} "
            f"for {request.secondary_metric.replace('_', ' ')} and needs settled evidence "
            f"meeting {request.secondary_operator} {request.secondary_limit_pct:g}%"
        )
    return _ACTIONS[blocker]


def _placement_holds(tools: CaseTools, plan: Plan, options: tuple[WholeBooking, ...] | None):
    request = tools.request
    deliveries = {row["delivery_id"]: (row["ad_id"], row["scope_id"]) for row in tools.deliveries()}
    reports = defaultdict(lambda: defaultdict(list))
    for records, reason, relevant in (
        (tools.outcomes(), "insufficient_primary_evidence",
         lambda row: row["event"] == request.success_event and row["stage"] == "outcome"),
        (tools.secondary(), "secondary_limit_unverified", lambda row: row["metric"] == request.secondary_metric),
    ):
        for row in records:
            key = deliveries.get(row["delivery_id"])
            if key is not None and relevant(row) and row["settles_on"]:
                reports[key][reason].append(row)

    by_key = {option.key: option for option in options or ()}
    result = []
    for candidate in plan.candidates:
        option = by_key.get(candidate.key)
        if options is not None and option is None:
            continue
        reasons = option.blockers if option else candidate.blockers
        for blocker in reasons:
            # Eligibility is the prerequisite for other changes to this placement.
            if not candidate.eligible and blocker != "ineligible_scope":
                continue
            if blocker in {"ad_cap_exhausted", "scope_cap_exhausted"} and options is None:
                continue
            action = _status_action(tools, candidate, blocker)
            dates = sorted({date.fromisoformat(row["settles_on"]) for row in reports[candidate.key][blocker]})
            expected_on = dates[-1] if dates else None
            detail = f"{candidate.ad_id} in {candidate.scope_id} {action}."
            if expected_on is not None:
                if expected_on < request.as_of:
                    detail += f" The recorded {expected_on.isoformat()} date has passed. Obtain an updated report."
                else:
                    detail += f" The latest recorded settlement is expected {expected_on.isoformat()}."
                    if request.decision_deadline and expected_on > request.decision_deadline:
                        detail += f" That falls after the {request.decision_deadline.isoformat()} decision deadline."
            result.append(BudgetHold(blocker, detail, candidate.evidence_ids, *candidate.key, expected_on))
    # Show actionable evidence before ineligible alternatives, and separate report types.
    return sorted(result, key=lambda item: (
        item.reason == "ineligible_scope", item.expected_on is None,
        item.reason, item.scope_id, item.ad_id,
    ))


def _binding_caps(tools: CaseTools, plan: Plan) -> list[BudgetHold]:
    """Identify limits with less than a cent of headroom at the verified spend."""
    by_key = {line.key: line.amount_usd for line in plan.allocations}
    scope_spend = defaultdict(lambda: ZERO)
    for line in plan.allocations:
        scope_spend[line.scope_id] += line.amount_usd
    request = tools.request
    limit_ids = {(row["ad_id"], row["scope_id"]): row["limit_id"] for row in tools.scope().active_ad_limits}
    shared = request_shared_ad_cap(request)
    shared_spend = sum((line.amount_usd for line in plan.allocations
                       if shared and line.ad_id in shared.ad_ids), ZERO)
    holds = []
    seen_scopes = set()
    eligible = [candidate for candidate in plan.candidates if candidate.eligible]
    if shared and any(c.ad_id in shared.ad_ids and not c.blockers for c in eligible):
        ads = " and ".join(shared.ad_ids)
        if shared.amount_usd is None:
            holds.append(BudgetHold(
                "shared_cap_unverified", f"{ads} need a verified effective shared cap.",
                (request.case_id,),
            ))
        elif shared.amount_usd - shared_spend < CENT:
            holds.append(BudgetHold(
                "shared_cap_binding",
                f"{ads} use USD {shared_spend:.2f} of the USD {shared.amount_usd:.2f} shared cap. "
                "An effective higher shared cap would allow reconsideration.",
                (request.case_id,),
            ))
    for c in eligible:
        spent = by_key.get(c.key, ZERO)
        non_cap_blockers = set(c.blockers) - {"scope_cap_exhausted", "ad_cap_exhausted", "no_spend_room"}
        if non_cap_blockers:
            continue
        if c.scope_cap_usd is not None and c.scope_cap_usd - scope_spend[c.scope_id] < CENT and c.scope_id not in seen_scopes:
            seen_scopes.add(c.scope_id)
            holds.append(BudgetHold(
                "scope_cap_binding",
                f"{c.scope_id} uses USD {scope_spend[c.scope_id]:.2f} of its USD {c.scope_cap_usd:.2f} scope cap. "
                "Reconsider with an effective higher scope cap.",
                (request.case_id, c.scope_id), scope_id=c.scope_id,
            ))
        if c.ad_cap_usd is not None and c.ad_cap_usd - spent < CENT:
            holds.append(BudgetHold(
                "ad_cap_binding",
                f"{c.ad_id} in {c.scope_id} uses USD {spent:.2f} of its USD {c.ad_cap_usd:.2f} ad cap. "
                "Reconsider with an effective higher ad cap.",
                (request.case_id, limit_ids[c.key]), *c.key,
            ))
        if c.capacity_limit is not None and c.qualifying_outcomes:
            ceiling = Decimal(c.capacity_limit) * c.settled_spend_usd / c.qualifying_outcomes
            if ceiling - spent < CENT:
                ceiling = ceiling.quantize(CENT, rounding=ROUND_DOWN)
                holds.append(BudgetHold(
                    "capacity_binding",
                    f"{c.ad_id} in {c.scope_id} has {c.capacity_limit} units of remaining capacity, "
                    f"supporting up to USD {ceiling:.2f} at the settled rate. "
                    "Reconsider with more confirmed capacity.",
                    c.evidence_ids, *c.key,
                ))
    return holds


def budget_review(
    tools: CaseTools, plan: Plan, options: tuple[WholeBooking, ...] | None,
) -> BudgetReview | None:
    """Explain a positive balance without changing the verified rollout."""
    if plan.unallocated_budget_usd <= ZERO:
        return None
    holds = []
    request = tools.request
    if options is None:
        holds.extend(_binding_caps(tools, plan))
    elif plan.allocations:
        line, = plan.allocations
        selected = next(option for option in options if option.key == line.key)
        holds.append(BudgetHold(
            "one_block_limit",
            f"The request allows one full booking and already uses the signed USD {line.amount_usd:.2f} block "
            f"for {line.ad_id} in {line.scope_id}. Reconsider if a revised signed block can use more of "
            "the budget or the client authorizes another complete block.",
            (request.case_id, selected.quote_id), *line.key,
        ))
    elif not options:
        holds.append(BudgetHold(
            "missing_whole_booking_quote", "Obtain a current signed full-block quote and its matched delivery.",
            (request.case_id,),
        ))
    holds.extend(_placement_holds(tools, plan, options))
    if not holds:
        holds.append(BudgetHold(
            "missing_supported_placement", "Obtain a placement with verified eligibility, spend room, "
            "settled qualifying outcomes and a passing secondary review.", (request.case_id,),
        ))
    return BudgetReview(plan.unallocated_budget_usd, tuple(holds))
