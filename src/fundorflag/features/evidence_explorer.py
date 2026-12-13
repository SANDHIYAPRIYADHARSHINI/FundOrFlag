"""Render a case-level explanation from evaluated output and cutoff-visible evidence."""

from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch

from fundorflag.engine import build_plan
from fundorflag.engine.limits import request_shared_ad_cap
from fundorflag.io.output import atomic_text

_STYLE = """
:root { font: 16px system-ui,sans-serif; color: #182d26; background: #eef3ee; }
body { margin: 0; } header { background: #15342a; color: #f6fcf7; padding: 1.5rem; }
header div, main { max-width: 70rem; margin: auto; } main { padding: 1rem; }
a { color: #14563f; } header a { color: #e0f5e8; } h1 { margin: .75rem 0 .25rem; }
section { background: white; padding: 1rem; border: 1px solid #cbdace; border-radius: .65rem; margin: 1rem 0; }
h2 { margin-top: 0; } summary { cursor: pointer; font-weight: 650; padding: .65rem 0; }
details { border-top: 1px solid #d9e4dc; } dl { display: grid; grid-template-columns: minmax(9rem, 1fr) 3fr; gap: .5rem; }
dd { margin: 0; overflow-wrap: anywhere; } li { margin-bottom: .65rem; overflow-wrap: anywhere; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; }
:target { background: #e1f3df; } :focus-visible { outline: 2px solid #0b6849; }
@media (max-width: 36rem) { dl { grid-template-columns: 1fr; } dd { margin-bottom: .5rem; } }
"""


def _text(value) -> str:
    return escape(str(value) if value is not None else "Unavailable")


def _money(value) -> str:
    return f"USD {Decimal(str(value)):.2f}" if value is not None else "No recorded cap"


def _fields(items) -> str:
    return "<dl>" + "".join(f"<dt>{_text(key)}</dt><dd>{_text(value)}</dd>" for key, value in items) + "</dl>"


def _source_links(ids, anchors):
    return ", ".join(f'<a href="#{anchors[source]}">{escape(source)}</a>' for source in ids if source in anchors)


def _raw_sources(tools, wanted: set[str]) -> dict:
    evidence = defaultdict(list)
    scopes = tools.scope()
    sources = (
        (scopes.client_scopes + scopes.peer_scopes, "scope_id"),
        (scopes.active_ad_limits, "limit_id"),
        (tools.deliveries(), "delivery_id"),
        (tools.outcomes(), "report_id"),
        (tools.secondary(), "report_id"),
        (tools.ab_tests(), "comparison_id"),
        (tools.video_segments(), "segment_report_id"),
    )
    for records, key in sources:
        for row in records:
            if row[key] in wanted:
                evidence[row[key]].append(dict(row))
    for id_ in sorted(wanted):
        if fullmatch(r"ad_\d+", id_):
            evidence[id_].append(dict(tools.creative_inspect(id_).ad))
    request = tools.request
    evidence[request.case_id].append({
        "budget_usd": request.budget_usd, "objective": request.objective, "as_of": request.as_of,
        "decision_deadline": request.decision_deadline, "success_event": request.success_event,
        "outcome_value_usd": request.outcome_value_usd, "incentive_cost_usd": request.incentive_cost_usd,
        "secondary_metric": request.secondary_metric, "secondary_operator": request.secondary_operator,
        "secondary_limit_pct": request.secondary_limit_pct, "question": request.question,
    })
    return evidence


def _decision_fields(metric, candidate, request):
    primary, secondary = metric["primary"], metric["secondary"]
    count, spend = candidate.qualifying_outcomes, candidate.settled_spend_usd
    if request.objective == "cost_per_outcome" and count:
        primary_inputs = f"{_money(spend)} / {count} qualifying outcomes"
    elif request.objective == "net_value" and count is not None and request.outcome_value_usd is not None:
        primary_inputs = (
            f"{count} x ({_money(request.outcome_value_usd)} − {_money(request.incentive_cost_usd or 0)}) "
            f"− {_money(spend)}"
        )
    else:
        primary_inputs = f"{count if count is not None else 'Unavailable'} qualifying outcomes on {_money(spend)}"
    secondary_inputs = (
        f"{candidate.secondary_numerator} / {candidate.secondary_denominator} x 100"
        if candidate.secondary_denominator else "Awaiting a complete measured review"
    )
    if audit := candidate.secondary_audit:
        secondary_inputs = (
            f"Upper bound ({audit.observed_misroutes} observed + {audit.unresolved} unresolved) / "
            f"{audit.cohort_size} x 100 = {audit.worst_rate_pct:g}%"
        )
    secondary_value = f"{secondary['value']}%" if secondary["value"] is not None else "Unreported"
    primary_value = f"{primary['value']} {primary['unit']}" if primary["value"] is not None else "Unreported"
    status = {True: "passes", False: "fails", None: "unverified"}[candidate.meets_secondary_limit]
    return [
        ("Primary measurement", f"{primary['name']} · {primary['value']} {primary['unit']} · {primary['status']}"),
        ("Primary calculation", primary_inputs),
        ("Secondary measurement", f"{secondary['name']} · {secondary['value']}% · {secondary['status']}"),
        ("Secondary calculation", secondary_inputs),
        ("Secondary limit", f"{request.secondary_operator} {request.secondary_limit_pct:g}% · {status}"),
        ("Scope cap", _money(candidate.scope_cap_usd)),
        ("Ad cap", _money(candidate.ad_cap_usd)),
        ("Remaining capacity", candidate.capacity_limit),
        ("Placement spend ceiling", _money(candidate.spend_ceiling_usd)),
        ("Conservative ranking score", format(candidate.score, ".6g") if candidate.score is not None else None),
    ]


def _decision_reason(candidate, amount, metric, scopes_used, shared, shared_used, whole_booking):
    if candidate.blockers:
        return ", ".join(reason.replace("_", " ") for reason in candidate.blockers)
    if forecast := metric.get("booking_forecast"):
        if forecast["blockers"]:
            return ", ".join(reason.replace("_", " ") for reason in forecast["blockers"])
        if amount:
            return "Selected full signed booking. The plan allows one block."
        return "Eligible alternative under the one-block rule."
    if whole_booking:
        return "No effective signed block quote for this placement."
    if amount:
        return "Eligible placement with supported outcomes, a passing secondary check and available spend room."
    if candidate.scope_cap_usd is not None and scopes_used[candidate.scope_id] >= candidate.scope_cap_usd:
        return "Funded placements in this scope exhausted its cap."
    if shared and candidate.ad_id in shared.ad_ids:
        if shared.amount_usd is None:
            return "The shared cap is unverified at cutoff."
        if shared_used >= shared.amount_usd:
            return "Funded variants exhausted the shared cap."
    return "Eligible alternative that received no spend under the verified allocation and ranking."


def write_case_evidence(directory: Path, tools, row: dict, trace: dict) -> str:
    """Write one safe, standalone evidence page and return its filename."""
    request = tools.request
    case_id = request.case_id
    filename = (
        f"{case_id}.html" if fullmatch(r"case_\d+", case_id)
        else f"case-{sha256(case_id.encode()).hexdigest()}.html"
    )
    plan = build_plan(tools)
    citations = {entry["source_id"]: entry["detail"] for entry in row["evidence_refs_json"]}
    anchors = {source: f"source-{index}" for index, source in enumerate(citations, 1)}
    evidence = _raw_sources(tools, set(citations))
    brief = tools.brief()
    allocations = {(entry["ad_variant_id"], entry["scope"]["scope_id"]): entry["allocation_usd"]
                   for entry in row["allocations_json"]}
    metrics = {(entry["ad_variant_id"], entry["scope"]["scope_id"]): entry
               for entry in row["decision_metrics_json"]}
    scopes_used = defaultdict(Decimal)
    shared = request_shared_ad_cap(request)
    for (_, scope), amount in allocations.items():
        scopes_used[scope] += Decimal(str(amount))
    shared_used = sum((Decimal(str(value)) for (ad_id, _), value in allocations.items()
                       if shared and ad_id in shared.ad_ids), Decimal(0))
    holds = trace.get("budget_review", {}).get("holds", [])

    with atomic_text(directory / filename) as stream:
        stream.write(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(case_id)} · FundOrFlag Evidence</title><style>{_STYLE}</style>
<header><div><a href="../dashboard.html">Back to evaluation</a><h1>{escape(case_id)} · Evidence Explorer</h1>
<p>Evidence cutoff <time>{request.as_of.isoformat()}</time></p></div></header><main>
<section><h2>Budget decision</h2><p>{_text(row["rationale"])}</p>
{_fields((("Budget", _money(request.budget_usd)), ("Allocated", _money(sum(scopes_used.values()))),
          ("Unallocated", _money(row["unallocated_budget_usd"]))))}</section>
<section><h2>Placement decisions</h2>""")
        for candidate in plan.candidates:
            key = candidate.key
            amount = allocations.get(key, 0)
            metric = metrics.get(key)
            reason = _decision_reason(
                candidate, amount, metric or {}, scopes_used, shared, shared_used, "whole_bookings" in trace,
            )
            label = f"{key[0]} · {key[1]} · " + (f"Funded {_money(amount)}" if amount else "Unfunded")
            stream.write(f'<details{" open" if amount else ""}><summary>{escape(label)}</summary><p>{escape(reason)}</p>')
            if metric:
                fields = _decision_fields(metric, candidate, request)
                if forecast := metric.get("booking_forecast"):
                    fields += [("Signed block price", _money(forecast["quoted_spend_usd"])),
                               ("Projected qualifying outcomes", forecast["projected_qualifying_outcomes"])]
                if shared and candidate.ad_id in shared.ad_ids:
                    fields += [("Shared cap", _money(shared.amount_usd)), ("Shared spend", _money(shared_used))]
                stream.write(_fields(fields))
            if candidate.creative_clearance is not None:
                stream.write(f"<p>{_text(candidate.creative_clearance.detail)}</p>")
            stream.write(f'<p>Sources {_source_links(candidate.evidence_ids, anchors)}</p></details>')
        if not plan.candidates:
            stream.write("<p>No placement evidence was available at cutoff.</p>")
        stream.write("</section>")
        if holds:
            stream.write("<section><h2>What could release the balance</h2><ul>")
            for hold in holds:
                links = _source_links(hold["source_ids"], anchors)
                stream.write(f'<li>{_text(hold["detail"])} <span>{links}</span></li>')
            stream.write("</ul></section>")
        if row["comparisons_json"]:
            stream.write("<section><h2>Comparisons</h2><ul>")
            for entry in row["comparisons_json"]:
                key = entry.get("comparison_id")
                link = _source_links((key,), anchors) if key else "Proposed experiment"
                stream.write(f'<li>{link} · {_text(entry.get("finding", entry.get("decision_rule")))}</li>')
            stream.write("</ul></section>")
        stream.write("<section><h2>Cited source records</h2>")
        for id_, summary in citations.items():
            stream.write(f'<details id="{anchors[id_]}"><summary>{escape(id_)}</summary><p>{escape(summary)}</p>')
            if id_ == brief.source_path:
                stream.write(f"<pre>{escape(brief.text)}</pre>")
            for record in evidence.get(id_, ()):
                stream.write(_fields((key.replace("_", " "), value) for key, value in record.items()))
            stream.write("</details>")
        stream.write("""</section></main>
<script>
function revealSource() {
  const source = document.getElementById(location.hash.slice(1));
  if (source instanceof HTMLDetailsElement) source.open = true;
}
window.addEventListener('hashchange', revealSource);
revealSource();
</script></html>""")
    return filename
