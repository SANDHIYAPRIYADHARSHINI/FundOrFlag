"""Turn a verified engine plan into a challenge row and an auditable trace."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from fundorflag.engine import Candidate, Metric, Plan
from fundorflag.engine.bookings import WholeBooking, booking_options
from fundorflag.engine.limits import SharedAdCap, request_shared_ad_cap
from fundorflag.features.creative import CreativeProposal, plan_creatives
from fundorflag.features.experiments import ExperimentProposal, plan_experiment
from fundorflag.io.output import json_number
from fundorflag.tools import CaseTools
from fundorflag.tools.requests import Request
from fundorflag.verifier import verify_or_repair

from .model import ResponsesModel

_ACTIONS = {
    "ineligible_scope": "an eligible approval for the scope",
    "scope_cap_exhausted": "an updated scope cap",
    "ad_cap_exhausted": "an updated ad limit or capacity",
    "no_spend_room": "documented spend room",
    "insufficient_primary_evidence": "settled qualifying outcomes",
    "secondary_limit_failed": "comparable settled data that meets the secondary limit",
    "secondary_limit_unverified": "a complete secondary review that meets the limit",
    "creative_clearance_unverified": "a served asset that confirms the current creative clearance",
    "nonpositive_conservative_return": "stronger evidence of positive net contribution",
}
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True, slots=True)
class AgentResult:
    row: dict
    trace: dict
    model_usage: dict | None = None


def _amount(value: Decimal) -> str:
    return f"{value:.2f}"


def _metric(metric: Metric) -> dict:
    value = metric.value
    if isinstance(value, Decimal):
        value = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {"name": metric.name, "value": json_number(value), "unit": metric.unit, "status": metric.status}


def _booking_forecast(booking: WholeBooking) -> dict:
    return {
        "quote_id": booking.quote_id,
        "delivery_id": booking.delivery_id,
        "quoted_spend_usd": json_number(booking.price_usd),
        "projected_qualifying_outcomes": booking.projected_outcomes,
        "status": "projected" if booking.projected_outcomes is not None else "unavailable",
        "eligible": not booking.blockers,
        "blockers": list(booking.blockers),
    }


def _decision_metric(candidate: Candidate, request: Request, booking: WholeBooking | None = None) -> dict:
    result = {
        "ad_variant_id": candidate.ad_id,
        "scope": {"scope_id": candidate.scope_id},
        "spend_usd": json_number(candidate.settled_spend_usd),
        "qualifying_outcomes": candidate.qualifying_outcomes,
        "primary": _metric(candidate.primary),
        "secondary": _metric(candidate.secondary) | {
            "operator": request.secondary_operator,
            "limit": json_number(request.secondary_limit_pct),
            "meets_limit": candidate.meets_secondary_limit,
            "numerator": candidate.secondary_numerator,
            "denominator": candidate.secondary_denominator,
        },
    }

    if booking is not None:
        result["booking_forecast"] = _booking_forecast(booking)
    return result


def _shared_notes(notes: list[str]) -> list[str]:
    first = _SENTENCE.split(notes[0])
    return [line for line in dict.fromkeys(first) if line and all(line in note for note in notes)]


def _comparisons(tools: CaseTools, plan: Plan) -> list[dict]:
    comparisons = defaultdict(list)
    for row in tools.ab_tests():
        comparisons[row["comparison_id"]].append(row)
    placements = {candidate.key: candidate for candidate in plan.candidates}
    delivery_keys = {row["delivery_id"]: (row["ad_id"], row["scope_id"]) for row in tools.deliveries()}
    cohorts = defaultdict(set)
    for delivery_id, key in delivery_keys.items():
        cohorts[key].add(delivery_id)

    results = []
    for comparison_id, rows in comparisons.items():
        arms = defaultdict(set)
        for row in rows:
            arms[row["arm_id"]].add(row["delivery_id"])
        summaries = []
        arm_results = []
        for arm_id, delivery_ids in arms.items():
            details = []
            arm_metrics = []
            for key in sorted({delivery_keys[id_] for id_ in delivery_ids}):
                candidate = placements.get(key)
                if candidate is None or not cohorts[key].issubset(delivery_ids):
                    continue
                arm_metrics.append(_decision_metric(candidate, tools.request))
                primary = _metric(candidate.primary)
                secondary = _metric(candidate.secondary)
                secondary_result = {True: "passes", False: "fails", None: "unverified"}[
                    candidate.meets_secondary_limit
                ]
                details.append(
                    f"{key[0]} in {key[1]} had {primary['value']} {primary['unit']} for {primary['name']} "
                    f"({primary['status']}, {candidate.qualifying_outcomes} qualifying outcomes on "
                    f"USD {_amount(candidate.settled_spend_usd)}); "
                    f"{secondary['name']} was {secondary['value']}% ({secondary['status']}, "
                    f"{candidate.secondary_numerator}/{candidate.secondary_denominator}, {secondary_result})"
                )
            detail = ". ".join(details) or "A matching placement cohort could not be isolated"
            summaries.append(f"{arm_id} ({', '.join(sorted(delivery_ids))}): {detail}.")
            arm_results.append({
                "arm_id": arm_id, "delivery_ids": sorted(delivery_ids), "metrics": arm_metrics,
            })
        results.append({
            "status": "analyzed",
            "comparison_id": comparison_id,
            "arms": list(arms),
            "arm_results": arm_results,
            "varied": _shared_notes([row["changed_element"] for row in rows]),
            "held_fixed": _shared_notes([row["held_fixed"] for row in rows]),
            "finding": " ".join(summaries) + " Results describe the recorded arms as delivered.",
        })
    return results


def _evidence(
    tools: CaseTools, plan: Plan, brief_path: str, comparisons: list[dict],
    shared_cap: SharedAdCap | None, creatives: tuple[CreativeProposal, ...],
    experiment: ExperimentProposal,
) -> list[dict]:
    request = tools.request
    notes = {
        request.case_id: "Request budget, objective, cutoff, qualifying outcome, and secondary limit.",
        brief_path: "Campaign brief for the client goal, audience, and qualifying outcome.",
    }
    if shared_cap is not None:
        ads = " and ".join(shared_cap.ad_ids)
        if shared_cap.amount_usd is None:
            notes[request.case_id] += f" {ads} share a cap with no confirmed effective amount as of the cutoff."
        else:
            notes[request.case_id] += (
                f" {ads} share a USD {_amount(shared_cap.amount_usd)} cap effective {shared_cap.effective_on}."
            )
    scope = tools.scope()
    for row in scope.client_scopes:
        status = "Eligible" if row["eligible"] else "Ineligible"
        notes[row["scope_id"]] = (
            f"{status} scope for {row['region'] or row['country']}, with recorded cap {row['max_spend_usd']} USD."
            if row["max_spend_usd"] is not None else f"{status} scope for {row['region'] or row['country']}."
        )
    for candidate in plan.candidates:
        notes[candidate.ad_id] = "Catalog ad variant considered in the rollout decision."
    for row in scope.active_ad_limits:
        notes[row["limit_id"]] = (
            f"Effective ad limit for {row['ad_id']} in {row['scope_id']}. {row['reason']}"
        )
    for row in tools.deliveries():
        notes[row["delivery_id"]] = (
            f"Delivery of {row['ad_id']} in {row['scope_id']} on {row['delivery_date']} "
            f"with observed spend of {row['spend_usd']} USD."
        )
    for row in tools.outcomes():
        count = f"{row['count']} counted" if row["count"] is not None else "count unavailable"
        notes[row["report_id"]] = f"{row['event']} for {row['delivery_id']}: {count}."
    for row in tools.secondary():
        counts = (
            f"{row['numerator']} of {row['denominator']} reviewed"
            if row["numerator"] is not None else "numerator unavailable"
        )
        notes[row["report_id"]] = f"{row['metric']} for {row['delivery_id']}: {counts}."
    creative_ids = {item.item["ad_variant_id"] for item in creatives}
    creative_ids.update(candidate.ad_id for candidate in plan.candidates if candidate.creative_clearance)
    for ad_id in creative_ids:
        reviewed = tools.creative_inspect(ad_id)
        notes.setdefault(ad_id, "Catalog creative, body copy, and CTA for this creative observation.")
        for asset in reviewed.assets:
            if asset.local_file is not None:
                notes[asset.source_path] = f"Original media linked to {ad_id}, used to verify creative details."
    for segment in tools.video_segments():
        notes[segment["segment_report_id"]] = (
            f"Original video window {segment['segment_start_ms']}?{segment['segment_end_ms']} ms for "
            f"{segment['delivery_id']}. Recorded {segment['cta_clicks']} CTA clicks from "
            f"{segment['playbacks_at_start']} playbacks at the start."
        )
    comparison_ids = [item["comparison_id"] for item in comparisons if item["status"] == "analyzed"]
    if experiment.item and experiment.item.get("test_options"):
        for source_id in dict.fromkeys(choice["source_id"] for choice in experiment.item["test_options"]):
            notes[source_id] += " Source for experiment price, enrollment, or timing."
    for id_ in comparison_ids:
        notes[id_] = "Recorded arm membership and comparison design visible at cutoff."
    cited = dict.fromkeys((
        *plan.evidence_ids, brief_path, *comparison_ids, *experiment.evidence_ids,
        *(source_id for item in creatives for source_id in item.evidence_ids),
    ))
    return [{"source_id": id_, "detail": notes[id_]} for id_ in cited]


def _booking_rationale(plan: Plan, bookings: tuple[WholeBooking, ...]) -> str:
    listed = {booking.key: booking for booking in bookings}
    if plan.allocations:
        chosen = listed[plan.allocations[0].key]
        start = (
            f"Book {chosen.key[0]} in {chosen.key[1]} at its signed price of USD {_amount(chosen.price_usd)}. "
            f"Its matched delivery supports the highest eligible projection of {chosen.projected_outcomes} qualifying outcomes."
        )
    else:
        start = "Hold the budget until an eligible whole booking supports a positive qualifying outcome projection."
    details = []
    for booking in bookings:
        count = (
            f"{booking.projected_outcomes} projected qualifying outcomes"
            if booking.projected_outcomes is not None else "projection unavailable"
        )
        status = (
            f"hold: {', '.join(reason.replace('_', ' ') for reason in booking.blockers)}"
            if booking.blockers else "clears the booking checks"
        )
        details.append(f"{booking.key[0]} at USD {_amount(booking.price_usd)}: {count} ({status}).")
    return " ".join((
        start, *details, f"Leave USD {_amount(plan.unallocated_budget_usd)} unallocated under the one-block limit.",
    ))


def _rationale(
    request: Request, plan: Plan, shared_cap: SharedAdCap | None,
    bookings: tuple[WholeBooking, ...] | None,
) -> str:
    if bookings is not None:
        return _booking_rationale(plan, bookings)
    objective = {
        "cost_per_outcome": "cost per qualifying outcome",
        "max_confirmed_outcomes": "qualifying outcomes",
        "net_value": "net contribution",
    }[request.objective]
    by_key = {candidate.key: candidate for candidate in plan.candidates}
    if plan.allocations:
        booked = []
        for allocation in plan.allocations:
            candidate = by_key[allocation.key]
            booked.append(
                f"{allocation.ad_id} in {allocation.scope_id} (USD {_amount(allocation.amount_usd)}, "
                f"{_metric(candidate.primary)['value']} {candidate.primary.unit} primary result, "
                f"{_metric(candidate.secondary)['value']}% secondary result)"
            )
        start = f"Fund {', '.join(booked)} for {objective}."
    elif request.budget_usd:
        start = f"Hold the rollout budget until a placement supports {objective} and clears the secondary limit."
    else:
        start = "The request has no rollout budget."
    clearances = [c for c in plan.candidates if c.creative_clearance is not None]
    if clearances:
        start += " " + " ".join(
            f"{candidate.ad_id} in {candidate.scope_id}: {candidate.creative_clearance.detail}"
            for candidate in clearances
        )
    if shared_cap is not None:
        ads = " and ".join(shared_cap.ad_ids)
        if shared_cap.amount_usd is None:
            start += f" Hold spending on {ads} until the request establishes an effective shared cap."
        else:
            start += f" Apply the shared USD {_amount(shared_cap.amount_usd)} cap to {ads} together."
    if plan.unallocated_budget_usd:
        reasons = Counter(blocker for candidate in plan.candidates for blocker in candidate.blockers)
        evidence = [_ACTIONS[reason] for reason, _ in reasons.most_common(3)]
        if not evidence:
            evidence = ["an increase to the available spend ceilings"]
        next_reports = sorted(
            (day, candidate.ad_id, candidate.scope_id)
            for candidate in plan.candidates if candidate.eligible
            for day in candidate.expected_settlement_dates if day > request.as_of
        )
        date_note = ""
        if next_reports:
            day, ad_id, scope_id = next_reports[0]
            timing = " after the decision deadline" if request.decision_deadline and day > request.decision_deadline else ""
            date_note = f" The next recorded settlement is {ad_id} in {scope_id} on {day.isoformat()}{timing}."
        cap_note = " Booked placements used their supported spend room." if plan.allocations else ""
        return (
            f"{start} Leave USD {_amount(plan.unallocated_budget_usd)} unallocated.{cap_note} "
            f"Reconsider with {', '.join(evidence)}.{date_note}"
        )
    return start


def run_case(tools: CaseTools, model: ResponsesModel | None = None) -> AgentResult:
    """Assemble the authoritative output before optionally asking for a qualitative summary."""
    brief = tools.brief()
    verified = verify_or_repair(tools)
    plan, request = verified.plan, tools.request
    comparisons = _comparisons(tools, plan)
    bookings = booking_options(tools, plan.candidates)
    bookings_by_key = {option.key: option for option in bookings or ()}
    metrics = [_decision_metric(candidate, request, bookings_by_key.get(candidate.key)) for candidate in plan.candidates]
    shared_cap = request_shared_ad_cap(request)
    creatives = plan_creatives(tools, plan)
    experiment = plan_experiment(tools, plan, creatives)
    if experiment.item is not None:
        comparisons.append(experiment.item)
    evidence = _evidence(tools, plan, brief.source_path, comparisons, shared_cap, creatives, experiment)
    rationale = _rationale(request, plan, shared_cap, bookings)
    if experiment.note:
        rationale += " " + experiment.note
    if experiment.item and experiment.item.get("test_options"):
        status = experiment.item["feasibility"].replace("_", " ")
        cost = experiment.item["estimated_cost_usd"]
        rationale += f" Proposed test estimate: USD {cost:.2f}. Test status: {status}."
    usage = None
    explanation_mode = "deterministic"
    if model is not None:
        model_result = model.explain(request.case_id, {
            "question": request.question,
            "goal_and_decision": rationale,
            "comparison_available": bool(comparisons),
        })
        usage = model_result.usage
        summary = " ".join(model_result.text.split())
        if summary and len(summary) <= 300 and not any(char.isdigit() for char in summary):
            rationale += " " + summary
            explanation_mode = "model_assisted"
        else:
            explanation_mode = "deterministic_fallback"

    row = {
        "case_id": request.case_id,
        "allocations_json": [
            {"ad_variant_id": allocation.ad_id, "scope": {"scope_id": allocation.scope_id},
             "allocation_usd": json_number(allocation.amount_usd)}
            for allocation in plan.allocations
        ],
        "unallocated_budget_usd": _amount(plan.unallocated_budget_usd),
        "decision_metrics_json": metrics,
        "creative_recommendations_json": [proposal.item for proposal in creatives],
        "comparisons_json": comparisons,
        "evidence_refs_json": evidence,
        "rationale": rationale,
    }
    trace = {
        "case_id": request.case_id,
        "as_of": request.as_of.isoformat(),
        "brief_path": brief.source_path,
        "evidence_ids": [ref["source_id"] for ref in evidence],
        "placements": [
            {"ad_id": candidate.ad_id, "scope_id": candidate.scope_id, "blockers": candidate.blockers,
             "source_ids": candidate.evidence_ids}
            for candidate in plan.candidates
        ],
        "comparison_ids": [comparison["comparison_id"] for comparison in comparisons if comparison["status"] == "analyzed"],
        "proposed_experiment": experiment.item,
        "creative_recommendations": row["creative_recommendations_json"],
        "creative_clearances": [
            {"ad_id": c.ad_id, "scope_id": c.scope_id, "approved": c.creative_clearance.approved,
             "detail": c.creative_clearance.detail, "source_ids": c.creative_clearance.evidence_ids}
            for c in plan.candidates if c.creative_clearance is not None
        ],
        "allocation": row["allocations_json"],
        "unallocated_budget_usd": row["unallocated_budget_usd"],
        "verified": True,
        "repaired": verified.repaired,
        "initial_violations": [violation.code for violation in verified.initial_violations],
        "explanation_mode": explanation_mode,
    }
    if bookings is not None:
        trace["whole_bookings"] = [
            {"ad_id": option.key[0], "scope_id": option.key[1], **_booking_forecast(option)}
            for option in bookings
        ]
    if experiment.gate is not None:
        trace["experiment_gate"] = {
            "ad_id": experiment.gate.ad_id, "scope_id": experiment.gate.scope_id,
            "state": experiment.gate.state, "count": experiment.gate.count,
            "settles_on": experiment.gate.settled_on, "evidence_ids": experiment.gate.evidence_ids,
        }
    if shared_cap is not None:
        trace["request_shared_ad_cap"] = {
            "source_id": request.case_id,
            "ad_ids": list(shared_cap.ad_ids),
            "amount_usd": json_number(shared_cap.amount_usd),
            "effective_on": shared_cap.effective_on.isoformat() if shared_cap.effective_on else None,
        }
    return AgentResult(row, trace, usage)
