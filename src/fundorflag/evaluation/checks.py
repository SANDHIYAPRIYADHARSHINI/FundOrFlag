"""Replay evidence, reasoning, and decisions for an exported campaign plan."""

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP

from fundorflag.engine import Allocation, Candidate, Metric, build_plan
from fundorflag.engine.bookings import WholeBooking, booking_options
from fundorflag.engine.limits import request_shared_ad_cap
from fundorflag.features.experiment_terms import quote_slots, result_deadline
from fundorflag.features.experiments import assess_options, asks_for_experiment, zero_outcome_gate
from fundorflag.io import validate_row
from fundorflag.features.creative_evidence import media_evidence_ids
from fundorflag.tools import CaseTools
from fundorflag.tools.requests import Request
from fundorflag.verifier import verify_plan

from .creative import check_creative

_CREATIVE_REQUEST = re.compile(
    r"\b(?:propose|recommend|design|sketch|draft|make|write|describe|outline|give)\b"
    r"[^.!?]{0,75}\b(?:storyboard|creative brief|new creative|video edit|opening edit|opening shot|"
    r"opening-shot|opening cut|new opener|new headline|new caption|testable sentence|test edit)\b",
    re.IGNORECASE,
)
_CLAIM_NUMBER = re.compile(r"(?<![\w.])[+-]?\d+(?:\.\d+)?(?!\w|\.\d)")
_CAUSAL = re.compile(r"\b(?:caused|proved|proves|isolated lift|drove the lift)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Finding:
    area: str
    code: str
    detail: str
    review: bool = False


@dataclass(frozen=True, slots=True)
class Verdict:
    case_id: str
    findings: tuple[Finding, ...]
    evidence_count: int = 0
    metric_count: int = 0
    allocation_count: int = 0

    @property
    def status(self) -> str:
        if any(not finding.review for finding in self.findings):
            return "FAIL"
        return "REVIEW" if self.findings else "PASS"


def _check_trace(
    tools: CaseTools, row: dict, trace: dict | None, cited: set[str]
) -> list[Finding]:
    if trace is None:
        return [Finding("Evidence", "missing_trace", "The run has no trace for this case.")]
    problems = []
    as_of = tools.request.as_of.isoformat()
    if trace.get("case_id") != tools.request.case_id or trace.get("as_of") != as_of:
        problems.append(Finding("Evidence", "trace_context", "Trace case or evidence cutoff differs from the request."))
    if trace.get("brief_path") != tools.brief().source_path:
        problems.append(Finding("Evidence", "wrong_brief", "Trace does not identify the matched campaign brief."))
    trace_ids = trace.get("evidence_ids")
    if not isinstance(trace_ids, list) or not all(isinstance(id_, str) for id_ in trace_ids) or set(trace_ids) != cited:
        problems.append(Finding("Evidence", "trace_sources", "Trace and CSV cite different source IDs."))
    if trace.get("creative_recommendations", []) != row["creative_recommendations_json"]:
        problems.append(Finding("Evidence", "trace_creative", "Trace and CSV give different creative recommendations."))
    if (
        trace.get("allocation") != row["allocations_json"]
        or trace.get("unallocated_budget_usd") != row["unallocated_budget_usd"]
        or trace.get("verified") is not True
    ):
        problems.append(Finding("Decision", "trace_plan", "Trace allocation, balance, or verification disagrees with the CSV."))
    return problems


def _known_sources(tools: CaseTools) -> set[str]:
    cutoff = tools.request.as_of.isoformat()
    scope = tools.scope()
    known = {tools.request.case_id, tools.request.campaign_id, tools.brief().source_path}
    known.update(row["scope_id"] for row in scope.client_scopes + scope.peer_scopes)
    ads = {row["ad_id"] for row in scope.active_ad_limits}
    for row in scope.active_ad_limits:
        if max(row["reported_on"], row["effective_on"]) <= cutoff:
            known.update((row["limit_id"], row["ad_id"]))
    for row in tools.deliveries():
        if row["delivery_date"] <= cutoff:
            known.update((row["delivery_id"], row["ad_id"]))
            ads.add(row["ad_id"])
    for rows, key in (
        (tools.outcomes(), "report_id"), (tools.secondary(), "report_id"),
        (tools.ab_tests(), "comparison_id"), (tools.video_segments(), "segment_report_id"),
    ):
        known.update(row[key] for row in rows if row["reported_on"] <= cutoff)
    return known | media_evidence_ids(tools, ads)


def _metric_matches(exported: dict, expected: Metric) -> bool:
    expected_value = expected.value
    if isinstance(expected_value, Decimal):
        expected_value = expected_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    actual = exported["value"]
    return (
        exported["name"] == expected.name
        and exported["unit"] == expected.unit
        and exported["status"] == expected.status
        and (actual is None if expected_value is None else actual is not None and Decimal(str(actual)) == expected_value)
    )


def _placement_matches(entry: dict, candidate: Candidate, request: Request) -> bool:
    secondary = entry["secondary"]
    return (
        _metric_matches(entry["primary"], candidate.primary)
        and _metric_matches(secondary, candidate.secondary)
        and secondary["operator"] == request.secondary_operator
        and Decimal(str(secondary["limit"])) == request.secondary_limit_pct
        and secondary["meets_limit"] is candidate.meets_secondary_limit
        and ("spend_usd" not in entry or Decimal(str(entry["spend_usd"])) == candidate.settled_spend_usd)
        and ("qualifying_outcomes" not in entry or entry["qualifying_outcomes"] == candidate.qualifying_outcomes)
        and ("numerator" not in secondary or secondary["numerator"] == candidate.secondary_numerator)
        and ("denominator" not in secondary or secondary["denominator"] == candidate.secondary_denominator)
    )


def _arm_findings(entry, records, cohorts, candidates, request) -> list[Finding]:
    id_ = entry["comparison_id"]
    results = entry.get("arm_results", [])
    if not results:
        return [Finding("Reasoning", "unstructured_arm_results", f"{id_} has no recomputable arm metrics.", review=True)]
    members = defaultdict(set)
    for record in records:
        members[record["arm_id"]].add(record["delivery_id"])
    result_ids = [item["arm_id"] for item in results]
    if set(result_ids) != set(members) or len(result_ids) != len(members):
        return [Finding("Evidence", "wrong_arm_membership", id_)]

    findings = []
    supported_numbers = set()
    for result in results:
        delivery_ids = members[result["arm_id"]]
        if set(result["delivery_ids"]) != delivery_ids:
            findings.append(Finding("Evidence", "wrong_arm_deliveries", f"{id_} / {result['arm_id']}"))
            continue
        usable = {
            key for key, ids in cohorts.items()
            if key in candidates and ids.issubset(delivery_ids)
        }
        metrics = {
            (item["ad_variant_id"], item["scope"]["scope_id"]): item for item in result["metrics"]
        }
        if set(metrics) != usable or len(metrics) != len(result["metrics"]):
            findings.append(Finding("Reasoning", "wrong_arm_cohort", f"{id_} / {result['arm_id']}"))
            continue
        if not usable:
            findings.append(Finding(
                "Reasoning", "arm_cohort_review", f"{id_} / {result['arm_id']} needs disaggregated metrics.", review=True,
            ))
        for key, metric in metrics.items():
            if not _placement_matches(metric, candidates[key], request):
                findings.append(Finding("Reasoning", "arm_metric_mismatch", f"{id_} / {result['arm_id']}"))
                continue
            observed_values = (
                metric["primary"]["value"], metric["secondary"]["value"], metric.get("spend_usd"),
                metric.get("qualifying_outcomes"), metric["secondary"].get("numerator"),
                metric["secondary"].get("denominator"), metric["secondary"]["limit"],
            )
            supported_numbers.update(Decimal(str(value)) for value in observed_values if value is not None)
    claimed = {Decimal(number) for number in _CLAIM_NUMBER.findall(entry["finding"])}
    if claimed - supported_numbers:
        findings.append(Finding("Reasoning", "unsupported_comparison_number", id_))
    return findings


def _experiment_findings(
    tools: CaseTools, row: dict, trace: dict | None, proposals: list[dict],
    cited: set[str], candidates: dict[tuple[str, str], Candidate],
) -> list[Finding]:
    request = tools.request
    gate = zero_outcome_gate(tools)
    quotes = quote_slots(request, tools.scope().active_ad_limits)
    needs_design = asks_for_experiment(request.question) or bool(quotes) or gate is not None
    findings = []
    if gate is not None:
        observed_gate = trace.get("experiment_gate", {}) if trace else {}
        if observed_gate.get("state") != gate.state or observed_gate.get("count") != gate.count:
            findings.append(Finding("Evidence", "experiment_gate_trace", "The trace disagrees with the settled-zero check."))
        if set(gate.evidence_ids) - cited:
            findings.append(Finding("Evidence", "experiment_gate_sources", "The measured-zero gate needs its current cohort sources."))
        if gate.state != "settled_zero":
            if proposals:
                findings.append(Finding("Reasoning", "experiment_gate", "The eligible cohort has not settled at zero."))
            return findings

    if not proposals:
        if needs_design:
            findings.append(Finding("Reasoning", "missing_test_design", "The request asks for an experiment design.", review=True))
        return findings
    if len(proposals) != 1:
        findings.append(Finding("Reasoning", "multiple_experiments", "Choose one controlled follow-up for this case."))
    if trace is not None and trace.get("proposed_experiment") != proposals[0]:
        findings.append(Finding("Evidence", "trace_experiment", "The trace and CSV describe different experiments."))

    remaining = Decimal(row["unallocated_budget_usd"])
    options, selected = assess_options(quotes, remaining, request)
    deadline = result_deadline(request)
    for proposal in proposals:
        if len(proposal["arms"]) != 2 or len(proposal["varied"]) != 1 or not proposal["held_fixed"]:
            findings.append(Finding("Reasoning", "incomplete_test_design", "Use two arms, one changed element, and stated controls."))
        control = proposal.get("control")
        if control:
            key = control["ad_variant_id"], control["scope"]["scope_id"]
            candidate = candidates.get(key)
            if candidate is None or not candidate.eligible or (
                candidate.creative_clearance is not None and not candidate.creative_clearance.approved
            ):
                findings.append(Finding("Decision", "invalid_test_control", f"{key[0]} in {key[1]} is not a supported control."))
            if gate is not None and key != (gate.ad_id, gate.scope_id):
                findings.append(Finding("Reasoning", "wrong_gated_test_control", "The control is not the named settled-zero variant."))
            if quotes and quotes[0].ad_id and key != (quotes[0].ad_id, quotes[0].scope_id):
                findings.append(Finding("Reasoning", "wrong_quoted_test_control", "The signed quote applies to another control."))
        if "estimated_cost_usd" in proposal:
            cost = Decimal(str(proposal["estimated_cost_usd"]))
            balance = Decimal(str(proposal["available_for_test_usd"]))
            if remaining != balance or proposal["fits_budget"] != (cost <= balance):
                findings.append(Finding("Reasoning", "test_budget", "Test feasibility must use the post-rollout balance."))
        if options:
            for option in options:
                if option["source_id"] not in cited:
                    findings.append(Finding("Evidence", "uncited_test_quote", option["source_id"]))
            if proposal.get("test_options") != options:
                findings.append(Finding("Reasoning", "test_quote_details", "Quoted cost, sample, or timing differs from the source-derived slot."))
            if proposal.get("selected_option") != selected:
                findings.append(Finding("Reasoning", "test_slot_choice", "Use the largest feasible slot or defer all slots."))
            representative = next((item for item in options if item["name"] == selected), None)
            if representative is None:
                representative = min(options, key=lambda item: (
                    item.get("result_on") or "9999-12-31", Decimal(str(item["estimated_cost_usd"])),
                ))
            if proposal.get("estimated_cost_usd") != representative["estimated_cost_usd"]:
                findings.append(Finding("Reasoning", "test_cost", "The test estimate disagrees with the applicable quote."))
            if proposal.get("fits_deadline") != representative.get("fits_deadline"):
                findings.append(Finding("Reasoning", "test_timing", "The readout assessment disagrees with the quoted enrollment and calendar."))
        if deadline and ("fits_deadline" not in proposal or proposal.get("result_deadline") != deadline.isoformat()):
            findings.append(Finding("Reasoning", "missing_test_timing", "Include the requested result deadline and whether the test can meet it."))
    return findings


def _comparison_findings(
    tools: CaseTools, row: dict, cited: set[str], candidates: dict[tuple[str, str], Candidate],
    trace: dict | None,
) -> list[Finding]:
    observed = defaultdict(list)
    cohorts = defaultdict(set)
    for delivery in tools.deliveries():
        cohorts[delivery["ad_id"], delivery["scope_id"]].add(delivery["delivery_id"])
    for record in tools.ab_tests():
        observed[record["comparison_id"]].append(record)
    proposals = [entry for entry in row["comparisons_json"] if entry["status"] == "proposed"]
    analyzed = [entry for entry in row["comparisons_json"] if entry["status"] == "analyzed"]
    findings = []
    seen = set()
    for entry in analyzed:
        id_ = entry["comparison_id"]
        records = observed.get(id_)
        if id_ in seen:
            findings.append(Finding("Reasoning", "duplicate_comparison", id_))
        seen.add(id_)
        if not records or {record["arm_id"] for record in records} != set(entry["arms"]):
            findings.append(Finding("Evidence", "unavailable_comparison_arms", id_))
            continue
        if id_ not in cited:
            findings.append(Finding("Evidence", "uncited_comparison", id_))
        if any(arm not in entry["finding"] for arm in entry["arms"]):
            findings.append(Finding("Reasoning", "missing_arm_results", f"{id_} needs a reported result for each arm."))
        findings.extend(_arm_findings(entry, records, cohorts, candidates, tools.request))
        varied = " ".join(record["changed_element"] for record in records).casefold()
        if _CAUSAL.search(entry["finding"]) and (
            len(entry["varied"]) != 1 or "changed in both" in varied or "multiple" in varied
        ):
            findings.append(Finding("Reasoning", "confounded_causal_claim", id_))

    for id_ in sorted(observed.keys() - seen):
        findings.append(Finding("Reasoning", "missing_completed_comparison", id_, review=True))

    if _CREATIVE_REQUEST.search(tools.request.question) and not row["creative_recommendations_json"]:
        findings.append(Finding("Reasoning", "missing_creative_recommendation", "The request asks for a creative recommendation.", review=True))
    findings.extend(_experiment_findings(tools, row, trace, proposals, cited, candidates))
    for recommendation in row["creative_recommendations_json"]:
        findings.extend(Finding("Reasoning", code, detail) for code, detail in check_creative(tools, recommendation, cited))
    return findings


def _booking_forecast_matches(forecast: dict | None, quote: WholeBooking) -> bool:
    return (
        forecast is not None and forecast["quote_id"] == quote.quote_id
        and forecast["delivery_id"] == quote.delivery_id
        and Decimal(str(forecast["quoted_spend_usd"])) == quote.price_usd
        and forecast["projected_qualifying_outcomes"] == quote.projected_outcomes
        and forecast["status"] == ("projected" if quote.projected_outcomes is not None else "unavailable")
        and forecast["eligible"] is (not quote.blockers)
        and tuple(forecast["blockers"]) == quote.blockers
    )


def evaluate_case(tools: CaseTools, row: dict, trace: dict | None) -> Verdict:
    """Rebuild the source-derived plan and assess the exported row independently of its trace."""
    request = tools.request
    try:
        validate_row(row, request.budget_usd)
    except (ValueError, TypeError, KeyError, ArithmeticError) as error:
        return Verdict(request.case_id, (Finding("Decision", "invalid_output", str(error)),))

    cited = {entry["source_id"] for entry in row["evidence_refs_json"]}
    expected = build_plan(tools)
    candidates = {candidate.key: candidate for candidate in expected.candidates}
    known = _known_sources(tools)
    findings = _check_trace(tools, row, trace, cited)
    for source_id in sorted(cited - known):
        findings.append(Finding("Evidence", "unavailable_source", f"{source_id} is not visible in this case at cutoff."))

    bookings = booking_options(tools, expected.candidates)
    bookings_by_key = {option.key: option for option in bookings or ()}
    checked_forecasts = set()
    metrics = row["decision_metrics_json"]
    for entry in metrics:
        key = entry["ad_variant_id"], entry["scope"]["scope_id"]
        candidate = candidates.get(key)
        if candidate is None:
            findings.append(Finding("Evidence", "unknown_metric_placement", f"{key[0]} in {key[1]}"))
            continue
        if not _placement_matches(entry, candidate, request):
            findings.append(Finding("Reasoning", "metric_mismatch", f"{key[0]} in {key[1]} disagrees with source counts or status."))

        if key in bookings_by_key:
            checked_forecasts.add(key)
            if not _booking_forecast_matches(entry.get("booking_forecast"), bookings_by_key[key]):
                findings.append(Finding("Reasoning", "booking_forecast", f"{key[0]} in {key[1]} does not match the signed block projection."))
    for key in sorted(bookings_by_key.keys() - checked_forecasts):
        findings.append(Finding("Reasoning", "missing_booking_forecast", f"{key[0]} in {key[1]} is missing its signed block projection."))

    engine_sources = set(expected.evidence_ids)
    submitted = replace(
        expected,
        case_id=row["case_id"],
        allocations=tuple(
            Allocation(item["ad_variant_id"], item["scope"]["scope_id"], Decimal(str(item["allocation_usd"])))
            for item in row["allocations_json"]
        ),
        unallocated_budget_usd=Decimal(row["unallocated_budget_usd"]),
        evidence_ids=tuple(sorted(cited & engine_sources)),
    )
    shared_cap = request_shared_ad_cap(request)
    if shared_cap is not None and shared_cap.amount_usd is None:
        findings.append(Finding(
            "Decision", "shared_cap_review", "The request names a shared ad cap without a verified amount at cutoff.",
            review=True,
        ))
    violations = verify_plan(tools, submitted)
    findings.extend(Finding(
        "Evidence" if violation.code.endswith("evidence_ref") else "Decision",
        violation.code, violation.detail,
    ) for violation in violations)
    if not violations and bookings is None:
        def objective(plan):
            return sum((candidates[line.key].score or Decimal(0)) * line.amount_usd for line in plan.allocations)

        if objective(submitted) + Decimal("0.000000001") < objective(expected):
            findings.append(Finding(
                "Decision", "weaker_supported_allocation",
                "An eligible allocation has a higher conservative objective value.", review=True,
            ))
    findings.extend(_comparison_findings(tools, row, cited, candidates, trace))
    return Verdict(request.case_id, tuple(findings), len(cited), len(metrics), len(submitted.allocations))
