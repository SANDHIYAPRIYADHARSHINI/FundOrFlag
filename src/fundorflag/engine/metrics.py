"""Build comparable delivery cohorts and the evidence behind each candidate."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from operator import eq, ge, gt, le, lt
from sqlite3 import Row

from fundorflag.features.creative_evidence import creative_clearance
from fundorflag.tools import CaseTools
from fundorflag.tools.requests import Request

from .models import Candidate, Metric, MetricStatus, ZERO
from .secondary_audit import routing_audit

_LIMIT_OPERATORS = {"<=": le, ">=": ge, "<": lt, ">": gt, "=": eq, "==": eq}
_ONE_SIDED_95_Z = Decimal("1.6448536269514722")


def money(value: int | float | str | None) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def meets_secondary_limit(operator: str, observed, threshold) -> bool:
    """Apply the request operator to exact, unrounded quantities."""
    compare = _LIMIT_OPERATORS.get(operator)
    if compare is None:
        raise ValueError(f"Unsupported secondary operator: {operator!r}")
    return compare(observed, threshold)


def _status(total: int, observed: int, pending: bool) -> MetricStatus:
    if observed:
        return "confirmed" if observed == total else "partial_window"
    return "pending" if pending else "unavailable"


def _unit_margin(request: Request) -> Decimal | None:
    if request.outcome_value_usd is None:
        return None
    return request.outcome_value_usd - (request.incentive_cost_usd or ZERO)


def _primary(
    request: Request, count: int | None, spend: Decimal, status: MetricStatus
) -> tuple[Metric, Decimal | None]:
    objective = request.objective
    margin = _unit_margin(request)
    if objective == "cost_per_outcome":
        value, unit = (spend / count if count else None), "USD"
        if status == "confirmed" and count == 0:
            status = "unavailable"
    elif objective == "max_confirmed_outcomes":
        value, unit = count, "count"
    elif objective == "net_value":
        value = count * margin - spend if count is not None and margin is not None else None
        unit = "USD"
        if margin is None:
            status = "unavailable"
    else:
        raise ValueError(f"Unsupported objective: {objective!r}")

    score = None
    if status == "confirmed" and count and spend > ZERO:
        # Invert the one-sided Poisson score test for a lower count bound.
        z = _ONE_SIDED_95_Z
        lower_count = ((Decimal(4 * count) + z * z).sqrt() - z) ** 2 / 4
        lower_rate = lower_count / spend
        if objective == "net_value" and margin is not None:
            score = lower_rate * margin - 1 if margin > ZERO else Decimal(-1)
        else:
            score = lower_rate
    return Metric(objective, value, unit, status), score


def _secondary(
    request: Request, deliveries: list[Row], reports: list[Row]
) -> tuple[Metric, bool | None, int | None, int | None]:

    by_delivery = {row["delivery_id"]: row for row in deliveries}
    measured = [row for row in reports if row["numerator"] is not None and row["denominator"]]
    windows = {row["window_days"] for row in measured}
    if len(windows) > 1:
        return Metric(request.secondary_metric, None, "percent", "unavailable"), None, None, None

    numerator = sum(row["numerator"] for row in measured) if measured else None
    denominator = sum(row["denominator"] for row in measured) if measured else None
    status = _status(len(deliveries), len(measured), any(row["settles_on"] for row in reports))
    if any(
        date.fromisoformat(by_delivery[row["delivery_id"]]["delivery_date"])
        + timedelta(days=row["window_days"]) > request.as_of
        for row in measured
    ):
        status = "partial_window"

    percent = Decimal(numerator * 100) / denominator if denominator else None
    # Cross-multiply so a rounded percentage cannot flip a boundary decision.
    meets = None
    if status == "confirmed" and denominator:
        meets = meets_secondary_limit(
            request.secondary_operator, Decimal(numerator * 100), request.secondary_limit_pct * denominator
        )
    return Metric(request.secondary_metric, percent, "percent", status), meets, numerator, denominator


def measure_cohort(request: Request, deliveries: list[Row], outcomes: dict[str, Row], secondary: dict[str, Row]):
    """Calculate qualifying results using exactly the supplied deliveries."""
    delivery_ids = [row["delivery_id"] for row in deliveries]
    primary_reports = [outcomes[id_] for id_ in delivery_ids if id_ in outcomes]
    secondary_reports = [secondary[id_] for id_ in delivery_ids if id_ in secondary]
    measured = {
        row["delivery_id"]: row["count"] for row in primary_reports if row["count"] is not None
    }
    definitions = {row["measurement_definition"] for row in primary_reports if row["measurement_definition"]}
    status = _status(len(deliveries), len(measured), any(row["settles_on"] for row in primary_reports))
    if len(definitions) > 1:
        measured.clear()
        status = "unavailable"
    count = sum(measured.values()) if measured else None
    spend = sum(
        (Decimal(str(row["spend_usd"])) for row in deliveries if row["delivery_id"] in measured),
        ZERO,
    )
    primary, score = _primary(request, count, spend, status)
    secondary_metric, meets, numerator, denominator = _secondary(request, deliveries, secondary_reports)

    return count, spend, primary, score, secondary_metric, meets, numerator, denominator


def _build_candidate(
    tools: CaseTools,
    key: tuple[str, str],
    scope: Row,
    cap: Row | None,
    deliveries: list[Row],
    outcomes: dict[str, Row],
    secondary: dict[str, Row],
) -> Candidate:
    request = tools.request
    count, spend, primary, score, secondary_metric, meets, numerator, denominator = measure_cohort(
        request, deliveries, outcomes, secondary,
    )
    audit = routing_audit(tools, deliveries, secondary) if meets is None else None
    if audit is not None:
        meets = audit.passes
    delivery_ids = [row["delivery_id"] for row in deliveries]
    primary_reports = [outcomes[id_] for id_ in delivery_ids if id_ in outcomes]
    secondary_reports = [secondary[id_] for id_ in delivery_ids if id_ in secondary]

    scope_cap = money(scope["max_spend_usd"])
    ad_cap = money(cap["max_spend_usd"]) if cap is not None else None
    capacity = cap["remaining_capacity"] if cap is not None else None
    ceilings = [value for value in (scope_cap, ad_cap) if value is not None]
    if capacity is not None:
        ceilings.append(Decimal(capacity) * spend / count if count else ZERO)

    source_ids = [request.case_id, key[0], key[1], *delivery_ids]
    if cap is not None:
        source_ids.append(cap["limit_id"])
    reason = dict(cap).get("reason", "") if cap is not None else ""
    clearance = creative_clearance(tools, key[0], deliveries, reason) if reason else None
    if clearance is not None:
        source_ids.extend(clearance.evidence_ids)
    source_ids.extend(row["report_id"] for row in primary_reports + secondary_reports)
    expected_settlement_dates = tuple(sorted({
        date.fromisoformat(row["settles_on"])
        for row in primary_reports + secondary_reports if row["settles_on"]
    }))
    return Candidate(
        ad_id=key[0],
        scope_id=key[1],
        eligible=scope["eligible"] == 1,
        primary=primary,
        secondary=secondary_metric,
        meets_secondary_limit=meets,
        settled_spend_usd=spend,
        qualifying_outcomes=count,
        secondary_numerator=numerator,
        secondary_denominator=denominator,
        scope_cap_usd=scope_cap,
        ad_cap_usd=ad_cap,
        capacity_limit=capacity,
        spend_ceiling_usd=min(ceilings, default=None),
        score=score,
        expected_settlement_dates=expected_settlement_dates,
        evidence_ids=tuple(dict.fromkeys(source_ids)),
        creative_clearance=clearance,
        secondary_audit=audit,
    )


def build_candidates(tools: CaseTools) -> tuple[Candidate, ...]:
    """Join the client scopes, latest effective caps, and measured delivery cohorts."""
    scope_evidence = tools.scope()
    scopes = {row["scope_id"]: row for row in scope_evidence.client_scopes}
    caps = {
        (row["ad_id"], row["scope_id"]): row for row in scope_evidence.active_ad_limits
        if row["scope_id"] in scopes
    }
    deliveries = defaultdict(list)
    for row in tools.deliveries():
        if row["ad_source"] == "campaign" and row["scope_id"] in scopes:
            deliveries[row["ad_id"], row["scope_id"]].append(row)
    outcomes = {
        row["delivery_id"]: row for row in tools.outcomes()
        if row["stage"] == "outcome" and row["event"] == tools.request.success_event
    }
    secondary = {
        row["delivery_id"]: row for row in tools.secondary()
        if row["metric"] == tools.request.secondary_metric
    }
    return tuple(
        _build_candidate(
            tools, key, scopes[key[1]], caps.get(key), deliveries[key], outcomes, secondary
        )
        for key in sorted(deliveries.keys() | caps.keys())
    )
