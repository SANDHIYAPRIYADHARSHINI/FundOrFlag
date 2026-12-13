"""Replay evidence, reasoning, and decisions for an exported campaign plan."""

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from fundorflag.engine import Allocation, Candidate, Metric, build_plan
from fundorflag.io import validate_row
from fundorflag.tools import CaseTools
from fundorflag.tools.requests import Request
from fundorflag.verifier import verify_plan

_TEST_REQUEST = re.compile(
    r"\b(?:propose|recommend|draft|design|sketch|plan|specify|outline|set up)\b"
    r"[^.!?]{0,115}\b(?:test|experiment|a/b|two arms?|follow-up|comparison)\b", re.IGNORECASE,
)
_CREATIVE_REQUEST = re.compile(
    r"\b(?:propose|recommend|design|sketch|draft|make|write|describe|outline|give)\b"
    r"[^.!?]{0,75}\b(?:storyboard|creative brief|new creative|video edit|opening edit|opening shot|"
    r"opening-shot|opening cut|new opener|new headline|new caption|testable sentence|test edit)\b",
    re.IGNORECASE,
)
_TEST_DUE = re.compile(
    r"\b(?:test|experiment|comparison|result|reports?|settle)\b[^.!?]{0,65}"
    r"\b(?:deadline|by \d|by [A-Z][a-z]+ \d|\bwithin \d+ (?:hours?|days?))\b",
    re.IGNORECASE,
)
_PER_ARM_PRICE = re.compile(
    r"\$\s*(\d+(?:\.\d+)?)[\s-]*(?:of media\s+)?(?:for\s+)?(?:per|each)[\s-]+arm",
    re.IGNORECASE,
)
_ONE_TIME_FEE = re.compile(
    r"(?:\$\s*(\d+(?:\.\d+)?)\s*(?:one[- ]time|setup|production|creative)\s+fee"
    r"|(?:one[- ]time|setup|production|creative)\s+\$\s*(\d+(?:\.\d+)?)\s+(?:setup\s+)?fee)",
    re.IGNORECASE,
)
_SHARED_ADS = re.compile(r"shared cap covers (ad_\d+) and (ad_\d+) together", re.IGNORECASE)
_SHARED_DATED_CAP = re.compile(
    r"shared cap published and effective on (\d{4}-\d{2}-\d{2}) (?:is|was) \$([\d,]+(?:\.\d+)?)",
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
    for row in scope.active_ad_limits:
        if max(row["reported_on"], row["effective_on"]) <= cutoff:
            known.update((row["limit_id"], row["ad_id"]))
    for row in tools.deliveries():
        if row["delivery_date"] <= cutoff:
            known.update((row["delivery_id"], row["ad_id"]))
    for rows, key in (
        (tools.outcomes(), "report_id"), (tools.secondary(), "report_id"),
        (tools.ab_tests(), "comparison_id"), (tools.video_segments(), "segment_report_id"),
    ):
        known.update(row[key] for row in rows if row["reported_on"] <= cutoff)
    return known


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


def _comparison_findings(
    tools: CaseTools, row: dict, cited: set[str], candidates: dict[tuple[str, str], Candidate]
) -> list[Finding]:
    request = tools.request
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
        findings.extend(_arm_findings(entry, records, cohorts, candidates, request))
        varied = " ".join(record["changed_element"] for record in records).casefold()
        if _CAUSAL.search(entry["finding"]) and (
            len(entry["varied"]) != 1 or "changed in both" in varied or "multiple" in varied
        ):
            findings.append(Finding("Reasoning", "confounded_causal_claim", id_))

    for id_ in sorted(observed.keys() - seen):
        findings.append(Finding("Reasoning", "missing_completed_comparison", id_, review=True))

    question = request.question
    if _TEST_REQUEST.search(question) and not proposals:
        findings.append(Finding("Reasoning", "missing_test_design", "The request asks for an experiment design.", review=True))
    if _CREATIVE_REQUEST.search(question) and not row["creative_recommendations_json"]:
        findings.append(Finding("Reasoning", "missing_creative_recommendation", "The request asks for a creative recommendation.", review=True))

    remaining = Decimal(row["unallocated_budget_usd"])
    per_arm = _PER_ARM_PRICE.search(question)
    fee = _ONE_TIME_FEE.search(question)
    for proposal in proposals:
        if not proposal["varied"] or not proposal["held_fixed"]:
            findings.append(Finding("Reasoning", "incomplete_test_design", "Proposed tests need a change and controls."))
        if "estimated_cost_usd" in proposal:
            cost = Decimal(str(proposal["estimated_cost_usd"]))
            balance = Decimal(str(proposal["available_for_test_usd"]))
            if remaining != balance or proposal["fits_budget"] != (cost <= balance):
                findings.append(Finding("Reasoning", "test_budget", "Test feasibility must use the post-rollout balance."))
            if per_arm:
                expected_cost = Decimal(per_arm.group(1)) * len(proposal["arms"])
                if fee:
                    expected_cost += Decimal(next(value for value in fee.groups() if value is not None))
                if cost != expected_cost:
                    findings.append(Finding("Reasoning", "test_cost", "The test estimate disagrees with the quoted arm prices."))
        elif per_arm:
            findings.append(Finding("Reasoning", "missing_test_cost", "Include the quoted arm prices in the test estimate."))
        if _TEST_DUE.search(question) and "fits_deadline" not in proposal:
            findings.append(Finding("Reasoning", "missing_test_timing", "Explain whether delivery and reporting fit the requested test deadline."))

    for recommendation in row["creative_recommendations_json"]:
        ad_id = recommendation["ad_variant_id"]
        if ad_id is not None and ad_id not in cited:
            findings.append(Finding("Evidence", "uncited_creative", ad_id))
        if recommendation.get("reference"):
            findings.append(Finding(
                "Reasoning", "creative_detail_review",
                "Confirm the timestamp, image detail, or copy reference against the original creative.", review=True,
            ))
    return findings


def _request_cap_finding(request: Request, allocations: tuple[Allocation, ...]) -> Finding | None:
    """Check combined ad caps stated directly in the request."""
    group = _SHARED_ADS.search(request.question)
    if group is None:
        return None
    snapshots = [
        (date.fromisoformat(raw_date), Decimal(amount.replace(",", "")))
        for raw_date, amount in _SHARED_DATED_CAP.findall(request.question)
    ]
    effective = [(day, amount) for day, amount in snapshots if day <= request.as_of]
    if not effective:
        return Finding(
            "Decision", "shared_cap_review", "The request names a shared ad cap without a verified amount at cutoff.",
            review=True,
        )
    effective_on, cap = max(effective)
    ids = group.groups()
    spend = sum((item.amount_usd for item in allocations if item.ad_id in ids), Decimal(0))
    if spend > cap:
        return Finding(
            "Decision", "request_shared_cap",
            f"{', '.join(ids)} receive USD {spend} against their USD {cap} shared cap effective {effective_on}.",
        )
    return None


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

    metrics = row["decision_metrics_json"]
    for entry in metrics:
        key = entry["ad_variant_id"], entry["scope"]["scope_id"]
        candidate = candidates.get(key)
        if candidate is None:
            findings.append(Finding("Evidence", "unknown_metric_placement", f"{key[0]} in {key[1]}"))
            continue
        if not _placement_matches(entry, candidate, request):
            findings.append(Finding("Reasoning", "metric_mismatch", f"{key[0]} in {key[1]} disagrees with source counts or status."))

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
    cap_finding = _request_cap_finding(request, submitted.allocations)
    if cap_finding:
        findings.append(cap_finding)
    violations = verify_plan(tools, submitted)
    findings.extend(Finding(
        "Evidence" if violation.code.endswith("evidence_ref") else "Decision",
        violation.code, violation.detail,
    ) for violation in violations)
    if not violations:
        def objective(plan):
            return sum((candidates[line.key].score or Decimal(0)) * line.amount_usd for line in plan.allocations)

        if not cap_finding and not _SHARED_ADS.search(request.question) and objective(submitted) + Decimal("0.000000001") < objective(expected):
            findings.append(Finding(
                "Decision", "weaker_supported_allocation",
                "An eligible allocation has a higher conservative objective value.", review=True,
            ))
    findings.extend(_comparison_findings(tools, row, cited, candidates))
    return Verdict(request.case_id, tuple(findings), len(cited), len(metrics), len(submitted.allocations))
