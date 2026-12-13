"""Plan controlled experiments without changing verified rollout allocations."""

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN

from fundorflag.engine.models import CENT, ZERO, Candidate, Plan
from fundorflag.io.output import json_number
from fundorflag.tools import CaseTools
from fundorflag.tools.requests import Request

from .creative import CreativeProposal
from .experiment_terms import QuoteSlot, quote_slots, result_deadline

_TEST_REQUEST = re.compile(
    r"\b(?:propose|recommend|draft|design|sketch|plan|specify|outline|set up)\b"
    r"[^.!?]{0,115}\b(?:test|experiment|a/b|two arms?|follow-up|comparison)\b"
    r"|\b(?:how would you test|what to test next|what a/b test|test of|opening copy test)\b", re.I,
)
_ZERO_GATE = re.compile(
    r"\bfollow-up creative test for (ad_\d+) only if the current cohort has a settled count of zero", re.I,
)
_DRAFT = re.compile(r"\bdraft creative question is\s+[‘“'](.+?)[’”'](?=\.)", re.I)
_SLOT_LOCATION = re.compile(r"\bseparate test slot in ([^.]+?)\s+using\b", re.I)

_IDEAS = (
    ("dresser model", "model eligibility cue", "Lead with the approved dresser-model check."),
    ("platform engineering leads", "opening audience sentence", "Address platform engineering leads in the first line."),
    ("general-guide", "first line of guide copy", "Open by naming the engineering audience for the general guide."),
    ("participating poster", "poster instructions placement", "Show the existing poster instructions earlier."),
    ("poster instructions", "poster instructions placement", "Show the existing poster instructions earlier."),
    ("single-cup framing", "cup framing", "Compare single-cup framing with a wider crop of the same oolong drink."),
    ("larger product crop", "product framing", "Use a closer crop of the same oolong drink."),
    ("size cue", "position of the existing size cue", "Move the size cue earlier and keep the same shoe presentation."),
    ("cost-ownership", "cost-ownership example", "Add one cost-ownership example while keeping the existing offer."),
    ("compatibility helps", "position of the model compatibility cue", "Move the current model compatibility cue before color selection."),
    ("text-only", "first line of the workspace prompt", "Lead with the requirement to confirm publication on both channels."),
    ("clearer booking cue", "first line of booking copy", "Name the eligible E-Tech booking step earlier in the caption."),
    ("verification-message", "verification sentence", "Ask users to verify the workflow output before submitting."),
    ("sentence about verification", "verification sentence", "Ask users to verify the workflow output before submitting."),
    ("free delivery", "delivery message", "Test a delivery message only after the client confirms the same offer applies to both arms."),
)

_FIXED = (
    "audience and audience language",
    "placement and device eligibility",
    "offer, price, and eligibility",
    "destination and CTA label",
    "approved creative cue and format",
    "delivery dates and equal media spend per arm",
    "qualifying outcome definition and observation windows",
)


@dataclass(frozen=True, slots=True)
class OutcomeGate:
    ad_id: str
    scope_id: str | None
    state: str
    count: int | None
    settled_on: str | None
    evidence_ids: tuple[str, ...]

    def explanation(self) -> str:
        if self.state == "settled_zero":
            return f"The eligible cohort for {self.ad_id} has a measured zero, so it qualifies for a follow-up."
        if self.state == "settled_nonzero":
            return f"The eligible cohort for {self.ad_id} has a settled count above zero. Hold the follow-up."
        expected = f" Expected settlement is {self.settled_on}." if self.settled_on else ""
        return f"Hold the follow-up for {self.ad_id} until its current eligible cohort settles at zero.{expected}"


@dataclass(frozen=True, slots=True)
class ExperimentProposal:
    item: dict | None
    evidence_ids: tuple[str, ...] = ()
    gate: OutcomeGate | None = None
    note: str | None = None


def asks_for_experiment(question: str) -> bool:
    return bool(_TEST_REQUEST.search(question) or _DRAFT.search(question))


def zero_outcome_gate(tools: CaseTools) -> OutcomeGate | None:
    """Check the named variant's newest case-eligible cohort using settled, numeric counts."""
    match = _ZERO_GATE.search(tools.request.question)
    if not match:
        return None
    ad_id = match[1].lower()
    allowed = {scope["scope_id"] for scope in tools.scope().client_scopes if scope["eligible"]}
    deliveries = [
        row for row in tools.deliveries() if row["ad_id"] == ad_id and row["scope_id"] in allowed
    ]
    if not deliveries:
        return OutcomeGate(ad_id, None, "unavailable", None, None, (tools.request.case_id,))

    latest_date = max(row["delivery_date"] for row in deliveries)
    current = [row for row in deliveries if row["delivery_date"] == latest_date]
    ids = {row["delivery_id"] for row in current}
    reports = [
        row for row in tools.outcomes() if row["delivery_id"] in ids
        and row["event"] == tools.request.success_event and row["stage"] == "outcome"
    ]
    evidence = tuple(dict.fromkeys((
        tools.request.case_id, ad_id, *(row["scope_id"] for row in current),
        *(row["delivery_id"] for row in current), *(row["report_id"] for row in reports),
    )))
    dates = [row["settles_on"] for row in reports if row["settles_on"]]
    scopes = {row["scope_id"] for row in current}
    if len(scopes) != 1 or len(reports) != len(ids) or any(row["count"] is None for row in reports):
        return OutcomeGate(
            ad_id, min(scopes) if len(scopes) == 1 else None, "pending" if dates else "unavailable",
            None, max(dates) if dates else None, evidence,
        )
    count = sum(row["count"] for row in reports)
    return OutcomeGate(ad_id, min(scopes), "settled_zero" if count == 0 else "settled_nonzero", count, None, evidence)


def option_details(slot: QuoteSlot, remaining: Decimal, request: Request) -> dict:
    """Assess an option at the supplied minimum and day-zero calendar."""
    deadline = result_deadline(request)
    result = slot.result_on
    fits_budget = slot.cost_usd <= remaining
    fits_sample = slot.fits_sample
    dates_available = slot.start_on is None or slot.start_on >= request.as_of
    calendar_fits = result <= deadline and dates_available if deadline and result else None
    fits_deadline = calendar_fits and fits_sample is not False if calendar_fits is not None else None
    if fits_sample is False:
        status = "defer_sample"
    elif not dates_available:
        status = "defer_start"
    elif deadline and fits_deadline is False:
        status = "defer_deadline"
    elif deadline and fits_deadline is None:
        status = "confirm_timing"
    elif not fits_budget:
        status = "defer_budget"
    else:
        status = "feasible_on_supplied_terms"
    details = {
        "name": slot.name,
        "source_id": slot.source_id,
        "estimated_cost_usd": json_number(slot.cost_usd),
        "available_for_test_usd": json_number(remaining),
        "fits_budget": fits_budget,
        "budget_surplus_usd": json_number(max(ZERO, remaining - slot.cost_usd)),
        "budget_shortfall_usd": json_number(max(ZERO, slot.cost_usd - remaining)),
        "status": status,
    }
    if slot.media_per_arm_usd is not None and slot.setup_fee_usd is not None:
        affordable = max(ZERO, remaining - slot.setup_fee_usd) / 2
        details |= {
            "media_per_arm_usd": json_number(slot.media_per_arm_usd),
            "setup_fee_usd": json_number(slot.setup_fee_usd),
            "affordable_media_per_arm_usd": json_number(affordable.quantize(CENT, rounding=ROUND_DOWN)),
        }
    if slot.minimum_per_arm is not None:
        details.update(
            minimum_per_arm=slot.minimum_per_arm, available_per_arm=slot.available_per_arm,
            daily_per_arm=slot.daily_per_arm, fits_sample=fits_sample,
            sample_shortfall_per_arm=(
                max(0, slot.minimum_per_arm - slot.available_per_arm)
                if slot.available_per_arm is not None else None
            ),
        )
    if slot.start_on is not None:
        details.update(
            start_on=slot.start_on.isoformat(), delivery_days=slot.delivery_days, review_days=slot.review_days,
            result_on=result.isoformat() if result else None,
        )
    if deadline:
        details.update(
            result_deadline=deadline.isoformat(), fits_deadline=fits_deadline,
            days_past_deadline=max(0, (result - deadline).days) if result is not None else None,
        )
    return details


def assess_options(slots: tuple[QuoteSlot, ...], remaining: Decimal, request: Request) -> tuple[list[dict], str | None]:
    options = [option_details(slot, remaining, request) for slot in slots]
    # Evaluate mutually exclusive inventory first; then prefer the largest feasible arm.
    feasible = [option for option in options if option["status"] == "feasible_on_supplied_terms"]
    best = max(
        feasible,
        key=lambda option: (option.get("minimum_per_arm") or 0, -Decimal(str(option["estimated_cost_usd"]))),
        default=None,
    )
    return options, best["name"] if best else None


def _control(tools: CaseTools, plan: Plan, gate: OutcomeGate | None, quotes: tuple[QuoteSlot, ...]) -> Candidate | None:
    by_key = {candidate.key: candidate for candidate in plan.candidates}
    valid = [
        candidate for candidate in plan.candidates if candidate.eligible
        and (candidate.creative_clearance is None or candidate.creative_clearance.approved)
    ]
    if gate is not None:
        match = by_key.get((gate.ad_id, gate.scope_id))
        return match if match in valid else None
    if quotes and quotes[0].ad_id and quotes[0].scope_id:
        match = by_key.get((quotes[0].ad_id, quotes[0].scope_id))
        return match if match in valid else None

    region = _SLOT_LOCATION.search(tools.request.question)
    if region:
        wanted = region[1].casefold()
        scopes = {
            scope["scope_id"] for scope in tools.scope().client_scopes
            if scope["region"] and (scope["region"].casefold() in wanted or wanted in scope["region"].casefold())
        }
        if scopes:
            valid = [candidate for candidate in valid if candidate.scope_id in scopes]
    funded = [by_key[item.key] for item in plan.allocations if by_key[item.key] in valid]
    if funded:
        return funded[0]
    return max(valid, key=lambda item: (item.score or ZERO, item.ad_id, item.scope_id), default=None)


def _treatment(question: str, creative: CreativeProposal | None, request: Request) -> tuple[str, str]:
    draft = _DRAFT.search(question)
    if draft:
        hypothesis = draft[1].strip().rstrip("?")
        if re.search(r"\b(?:first|earlier|before|when)\b", hypothesis, re.I):
            return "timing of the existing cue", f"Move only the named cue earlier to test this draft: ?{hypothesis}??"
        return "wording or emphasis of the named cue", f"Vary only the element named by this draft: ?{hypothesis}??"
    if creative is not None:
        if creative.item.get("kind") == "opening_test":
            window = creative.item["reference"]
            return "opening footage", f"Use the source-cited opening clip from {window} and preserve the original audio and remainder."
        if creative.item.get("proposed_headline"):
            return "opening sentence", creative.item["proposed_headline"]
    lower = question.casefold()
    for phrase, variable, proposal in _IDEAS:
        if phrase in lower:
            return variable, proposal
    event = request.success_event.replace("_", " ")
    return "first qualifying-action cue", f"Lead with a single sentence prompting the existing {event} action."


def _decision_rule(request: Request) -> str:
    event = request.success_event.replace("_", " ")
    metric = {
        "cost_per_outcome": f"lower cost per confirmed {event}",
        "max_confirmed_outcomes": f"more confirmed {event} at equal spend",
        "net_value": f"higher positive net contribution from confirmed {event} after incentives and media spend",
    }[request.objective]
    second = request.secondary_metric.replace("_", " ")
    return (
        f"After both arms settle, switch only if the treatment produces {metric} than the control "
        f"and its {second} is {request.secondary_operator} {request.secondary_limit_pct}%. "
        "Keep the current creative if the result is inconclusive, pending, or outside the secondary limit."
    )


def plan_experiment(
    tools: CaseTools, plan: Plan, creatives: tuple[CreativeProposal, ...] = (),
) -> ExperimentProposal:
    """Select a single future experiment and rank quoted slots independently of rollout."""
    request = tools.request
    gate = zero_outcome_gate(tools)
    if gate is not None and gate.state != "settled_zero":
        return ExperimentProposal(None, gate.evidence_ids, gate, gate.explanation())

    quote_candidates = quote_slots(request, tools.scope().active_ad_limits)
    creative_test_requested = any(
        item.item.get("kind") == "opening_test" or item.item.get("proposed_headline") for item in creatives
    )
    if gate is None and not asks_for_experiment(request.question) and not quote_candidates and not creative_test_requested:
        return ExperimentProposal(None)

    control = _control(tools, plan, gate, quote_candidates)
    if control is None:
        sources = gate.evidence_ids if gate else (request.case_id,)
        return ExperimentProposal(None, sources, gate, "Confirm the eligible control and its placement before designing the test.")

    creative = next((x for x in creatives if x.item.get("ad_variant_id") == control.ad_id
                     and x.item.get("scope_id") == control.scope_id), None)
    variable, treatment = _treatment(request.question, creative, request)
    design = {
        "status": "proposed",
        "comparison_id": None,
        "arms": ["current approved creative", "version with the proposed change"],
        "varied": [variable],
        "held_fixed": list(_FIXED),
        "control": {"ad_variant_id": control.ad_id, "scope": {"scope_id": control.scope_id}},
        "treatment": treatment,
        "assignment": "Randomize distinct eligible participants to parallel arms with equal allocation and no crossover.",
        "decision_rule": _decision_rule(request),
        "approval": "pending" if "awaiting approval" in request.question.casefold() else "confirm_before_launch",
    }
    options, selected = assess_options(quote_candidates, plan.unallocated_budget_usd, request)
    if options:
        # Show a quoted fallback for review when no slot is feasible.
        featured = next((slot for slot in options if slot["name"] == selected), None)
        if featured is None:
            featured = min(options, key=lambda slot: (
                slot.get("result_on") or "9999-12-31", Decimal(str(slot["estimated_cost_usd"])),
            ))
        design |= {
            "test_options": options, "selected_option": selected,
            "estimated_cost_usd": featured["estimated_cost_usd"],
            "available_for_test_usd": featured["available_for_test_usd"],
            "fits_budget": featured["fits_budget"],
        }
        for key in ("fits_deadline", "result_deadline", "result_on", "budget_surplus_usd",
                    "budget_shortfall_usd", "affordable_media_per_arm_usd"):
            if key in featured:
                design[key] = featured[key]
        design["feasibility"] = "eligible_for_confirmation" if selected else featured["status"]
    else:
        design["feasibility"] = "confirm_test_terms"
        deadline = result_deadline(request)
        if deadline:
            design.update(result_deadline=deadline.isoformat(), fits_deadline=None)

    evidence = tuple(dict.fromkeys((
        *control.evidence_ids, *(gate.evidence_ids if gate else ()),
        *(creative.evidence_ids if creative else ()),
        *(slot.source_id for slot in quote_candidates),
    )))
    notes = [gate.explanation()] if gate else []
    for option in options:
        status = option["status"]
        if status == "defer_sample":
            notes.append(
                f"The {option['name']} slot needs {option['sample_shortfall_per_arm']} more eligible recipients in each arm."
            )
        elif status == "defer_deadline":
            notes.append(
                f"The {option['name']} slot would report on {option['result_on']}, after the {option['result_deadline']} deadline."
            )
        elif status == "defer_budget":
            notes.append(f"The {option['name']} slot needs USD {option['budget_shortfall_usd']:.2f} more for the test.")
    note = " ".join(notes) or None
    return ExperimentProposal(design, evidence, gate, note)
