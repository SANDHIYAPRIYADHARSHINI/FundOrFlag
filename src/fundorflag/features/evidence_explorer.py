"""Render a case-level explanation from evaluated output and cutoff-visible evidence."""

from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch

from fundorflag.engine import build_plan
from fundorflag.engine.limits import request_shared_ad_cap
from fundorflag.io.dashboard_style import BASE_STYLES, backdrop_markup, brand_bar
from fundorflag.io.output import atomic_text

_STYLE = """
.hero.case{padding-block:1.65rem}
.case h1{font-size:clamp(2rem,4vw,3.15rem)}
.case-nav{display:flex;gap:.65rem;flex-wrap:wrap;margin:1rem 0}
.summary-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.75rem;margin:1rem 0}
.receipt{padding:1.15rem 1.35rem;margin-bottom:1rem}
.receipt p{line-height:1.75}
.receipt h2{margin-bottom:.55rem}
.case-panel{padding:1.15rem 1.35rem;margin:1rem 0;scroll-margin-top:1rem}
.accordion{border:1px solid var(--line);border-radius:.7rem;margin-top:.6rem;overflow:hidden;scroll-margin-top:1rem}
.accordion summary{font-weight:730;padding:.75rem .8rem;background:var(--raised);overflow-wrap:anywhere}
.accordion.funded summary{background:#1c382f;color:var(--good)}
.accordion p{padding:.65rem .85rem;overflow-wrap:anywhere}
.accordion a{font-size:.88rem}
.accordion dl{display:grid;grid-template-columns:minmax(9rem,1fr) 2.4fr;gap:.48rem .9rem;padding:.7rem .85rem;border-block:1px solid var(--line);font-size:.89rem}
.accordion dt{color:var(--muted)}
.accordion dd{margin:0;overflow-wrap:anywhere}
.accordion:target{border-color:#8272e3;box-shadow:0 0 0 2px #6f509ab0}
pre{white-space:pre-wrap;overflow-wrap:anywhere;padding:0 .85rem}
li{margin-bottom:.55rem;overflow-wrap:anywhere}
.source-filter{display:flex;flex-wrap:wrap;align-items:center;gap:.55rem;color:var(--muted);font-size:.84rem;margin:.8rem 0}
.source-filter input{flex:1;min-width:10rem;border:1px solid var(--line);border-radius:.5rem;background:var(--input);padding:.5rem}
@media(max-width:42rem){.case-panel,.receipt{padding:1rem}.summary-metrics{gap:.4rem}.metric{padding:.7rem}.accordion dl{grid-template-columns:1fr;gap:.2rem}.accordion dd{padding-bottom:.3rem}}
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


def write_case_evidence(directory: Path, tools, row: dict, trace: dict, *, backdrop: bool = False) -> str:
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

    reports = brand_bar("../dashboard.html", (("Back to dashboard", "../dashboard.html"),), backdrop=backdrop)
    stylesheet, background, script = backdrop_markup(backdrop, "../")
    sums = (("Campaign budget", _money(request.budget_usd)), ("Allocated", _money(sum(scopes_used.values()))),
            ("Unallocated", _money(row["unallocated_budget_usd"])))
    overview = "".join(
        f'<div class="metric"><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>' for label, value in sums
    )
    with atomic_text(directory / filename) as stream:
        stream.write(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(case_id)} | FundOrFlag Evidence</title>{stylesheet}<style>{BASE_STYLES}{_STYLE}</style></head><body>{background}{reports}
<main id="main" class="shell"><section class="hero case"><span class="eyebrow">Evidence Explorer</span>
<h1>{escape(case_id)}</h1><p>Evidence cutoff <time>{request.as_of.isoformat()}</time></p></section>
<nav class="case-nav" aria-label="Case sections"><a class="button" href="#placements">Placements</a>
<a class="button" href="#sources">Source records</a></nav>
<dl class="summary-metrics" aria-label="Budget totals">{overview}</dl>
<section class="panel receipt"><h2>Budget decision</h2><p>{_text(row["rationale"])}</p></section>
<section class="panel case-panel" id="placements"><h2>Placement decisions</h2>""")
        for candidate in plan.candidates:
            key = candidate.key
            amount = allocations.get(key, 0)
            metric = metrics.get(key)
            reason = _decision_reason(
                candidate, amount, metric or {}, scopes_used, shared, shared_used, "whole_bookings" in trace,
            )
            label = f"{key[0]} · {key[1]} · " + (f"Funded {_money(amount)}" if amount else "Unfunded")
            state = ' class="accordion funded" open' if amount else ' class="accordion"'
            stream.write(f'<details{state}><summary>{escape(label)}</summary><p>{escape(reason)}</p>')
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
            stream.write('<section class="panel case-panel"><h2>What could release the balance</h2><ul>')
            for hold in holds:
                links = _source_links(hold["source_ids"], anchors)
                stream.write(f'<li>{_text(hold["detail"])} <span>{links}</span></li>')
            stream.write("</ul></section>")
        if row["comparisons_json"]:
            stream.write('<section class="panel case-panel"><h2>Comparisons</h2><ul>')
            for entry in row["comparisons_json"]:
                key = entry.get("comparison_id")
                link = _source_links((key,), anchors) if key else "Proposed experiment"
                stream.write(f'<li>{link} · {_text(entry.get("finding", entry.get("decision_rule")))}</li>')
            stream.write("</ul></section>")
        stream.write('<section class="panel case-panel" id="sources"><h2>Cited source records</h2>'
                     '<label class="source-filter" id="source-filter" hidden>Find a source'
                     '<input id="source-search" type="search" placeholder="Search IDs or records"></label>'
                     '<p id="no-sources" class="muted" hidden>No matching sources.</p>')

        for id_, summary in citations.items():
            stream.write(f'<details class="accordion" id="{anchors[id_]}"><summary>{escape(id_)}</summary><p>{escape(summary)}</p>')
            if id_ == brief.source_path:
                stream.write(f"<pre>{escape(brief.text)}</pre>")
            for record in evidence.get(id_, ()):
                stream.write(_fields((key.replace("_", " "), value) for key, value in record.items()))
            stream.write("</details>")
        stream.write("""</section></main>
<script>
const search = document.getElementById('source-search');
const sources = [...document.querySelectorAll('#sources details')];
function filterSources() {
  const term = search.value.trim().toLowerCase();
  for (const source of sources) source.hidden = !source.textContent.toLowerCase().includes(term);
  document.getElementById('no-sources').hidden = sources.some(source => !source.hidden);
}
function revealSource() {
  const source = document.getElementById(location.hash.slice(1));
  if (source instanceof HTMLDetailsElement) {
    if (source.hidden) {
      search.value = '';
      filterSources();
    }
    source.open = true;
    source.scrollIntoView({block: 'start'});
  }
}
document.getElementById('source-filter').hidden = false;
search.addEventListener('input', filterSources);
window.addEventListener('hashchange', revealSource);
revealSource();
</script>""")
        stream.write(script + "</body></html>")
    return filename
