"""Render a self-contained browser view of the verified case findings."""

from html import escape
from pathlib import Path

from fundorflag.io.dashboard_style import BASE_STYLES, backdrop_markup, brand_bar
from fundorflag.io.output import atomic_text

_STYLE = """
.hero{display:grid;grid-template-columns:1fr auto;align-items:center;gap:2rem}
.audit{display:flex;align-items:center;gap:1rem;padding:.85rem 1.15rem .85rem .85rem;border:1px solid #ffffff33;border-radius:1.05rem;background:#ffffff0e}
.ring{display:grid;place-items:center;width:5.2rem;aspect-ratio:1;border-radius:50%;background:conic-gradient(#a6f0da var(--rate),#ffffff26 0)}
.ring strong{display:grid;place-items:center;width:calc(100% - .65rem);aspect-ratio:1;border-radius:50%;background:#262044;font-size:1.3rem;font-variant-numeric:tabular-nums}
.audit dl{display:grid;gap:.2rem;font-size:.84rem;color:#eee9ff;min-width:6rem}
.audit dl div{display:flex;justify-content:space-between;gap:1rem}
.audit dd{margin:0;font-weight:750}
.metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.85rem;margin:1rem 0 1.6rem}
.filters{display:flex;flex-wrap:wrap;gap:.7rem;padding:0 1.35rem 1rem}
.filter{display:grid;gap:.24rem;font-size:.79rem;color:var(--muted);font-weight:650}
.filter:first-of-type{flex:1 1 14rem}
.filter input,.filter select{min-height:2.55rem;width:100%;border:1px solid var(--line);background:var(--input);border-radius:.55rem;padding:.46rem .7rem;font-weight:500}
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:.9rem;min-width:39rem}
th,td{text-align:left;padding:.78rem 1.35rem;border-top:1px solid var(--line)}
thead th{color:var(--muted);background:#1d1832;font-size:.73rem;letter-spacing:.035em;white-space:nowrap}
tbody tr:hover{background:#2b2048}
td.num{font-variant-numeric:tabular-nums}
.case-link{font-weight:730;text-decoration:none}
.case-link:hover{text-decoration:underline}
.findings{margin:0}
.table-footer{display:flex;align-items:center;justify-content:space-between;gap:.55rem;flex-wrap:wrap;padding:.85rem 1.35rem;border-top:1px solid var(--line);font-size:.87rem;color:var(--muted)}
#page{min-width:5rem;text-align:center}
.empty{text-align:center;padding:2rem;color:var(--muted)}
.integrity{padding:1.15rem 1.35rem;margin-bottom:1rem;border-color:#9d5267}
@media(max-width:42rem){.hero{grid-template-columns:1fr;gap:1rem}.audit{width:max-content}.metrics{gap:.45rem}.metric{padding:.7rem}.filters{padding-inline:1rem}.table-footer{padding-inline:1rem}
table{min-width:0}th,td{padding:.62rem .48rem;overflow-wrap:anywhere}
th:first-child,td:first-child{padding-left:.85rem}
th:nth-child(4),th:nth-child(5),td:nth-child(4),td:nth-child(5){display:none}}
"""
_SCRIPT = """
const search = document.querySelector('#search');
const verdict = document.querySelector('#verdict');
const funding = document.querySelector('#funding');
const rows = [...document.querySelectorAll('tbody tr')];
const previous = document.querySelector('#previous');
const next = document.querySelector('#next');
const pageSize = 20;
let page = 1;
function render(reset = false) {
  if (reset) page = 1;
  const needle = search.value.trim().toLowerCase();
  const matches = rows.filter(row => (!verdict.value || row.dataset.verdict === verdict.value)
    && (!funding.value || row.dataset.funding === funding.value)
    && (!needle || row.textContent.toLowerCase().includes(needle)));
  const pages = Math.max(1, Math.ceil(matches.length / pageSize));
  page = Math.max(1, Math.min(page, pages));
  const start = (page - 1) * pageSize;
  const visible = new Set(matches.slice(start, start + pageSize));
  for (const row of rows) row.hidden = !visible.has(row);
  document.querySelector('#shown').textContent = matches.length
    ? `${start + 1}–${Math.min(start + pageSize, matches.length)} of ${matches.length} cases`
    : '0 matching cases';
  document.querySelector('#page').textContent = `Page ${page} of ${pages}`;
  document.querySelector('#empty').hidden = matches.length > 0;
  previous.disabled = page === 1;
  next.disabled = page === pages;
}
for (const control of [search, verdict, funding]) control.addEventListener('input', () => render(true));
previous.addEventListener('click', () => { page--; render(); });
next.addEventListener('click', () => { page++; render(); });
document.querySelector('#pagination').hidden = false;
render();
"""


def write_dashboard(path: Path, report, *, sample: bool, evidence_pages: dict[str, str] | None = None,
                    backdrop: bool = False) -> None:
    split = "Sample run" if sample else "Scored development run"
    evidence_pages = evidence_pages or {}
    count = len(report.verdicts)
    passed, review, failed = (report.counts.get(status, 0) for status in ("PASS", "REVIEW", "FAIL"))
    rate = passed * 100 / count if count else 0
    cards = (
        ("Cases evaluated", count),
        ("Evidence pages", len(evidence_pages)),
        ("Funded placements", sum(item.allocation_count for item in report.verdicts)),
    )
    totals = "".join(f'<div class="metric"><dt>{label}</dt><dd>{value:,}</dd></div>' for label, value in cards)
    integrity = ""
    if report.run_issues:
        items = "".join(f"<li>{escape(issue)}</li>" for issue in report.run_issues)
        integrity = f'<section class="panel integrity"><h2>Run integrity</h2><ul>{items}</ul></section>'

    rows = []
    for item in report.verdicts:
        findings = "".join(
            f"<li><strong>{escape(f.area)} · {escape(f.code)}</strong> {escape(f.detail)}</li>"
            for f in item.findings
        )
        detail = f'<ul class="findings">{findings}</ul>' if findings else '<span class="muted">All checks passed</span>'
        label = escape(item.case_id)
        if page := evidence_pages.get(item.case_id):
            label = f'<a class="case-link" href="evidence/{escape(page)}">{label}</a>'
        funding = "funded" if item.allocation_count else "unfunded"
        rows.append(
            f'<tr data-verdict="{item.status}" data-funding="{funding}"><th scope="row">{label}</th>'
            f'<td><span class="pill {item.status.lower()}">{item.status}</span></td>'
            f'<td class="num">{item.allocation_count}</td><td class="num">{item.metric_count}</td>'
            f'<td class="num">{item.evidence_count}</td><td>{detail}</td></tr>'
        )
    header = brand_bar("dashboard.html", (("Case report", "evaluation.html"), ("Usage report", "usage_report.html")),
                       backdrop=backdrop)
    stylesheet, background, script = backdrop_markup(backdrop)
    with atomic_text(path) as stream:
        stream.write(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>FundOrFlag · Evaluation</title>{stylesheet}<style>{BASE_STYLES}{_STYLE}</style></head><body>{background}{header}
<main class="shell" id="main">
<section class="hero" aria-labelledby="title">
<div><span class="eyebrow">{split}</span><h1 id="title">Evaluation dashboard</h1>
<p>Every dollar has a receipt.</p></div>
<div class="audit"><div class="ring" style="--rate:{rate:.2f}%" aria-label="{rate:.1f}% of cases passed"><strong>{rate:.0f}%</strong></div>
<dl><div><dt>Passed</dt><dd>{passed:,}</dd></div><div><dt>Review</dt><dd>{review:,}</dd></div>
<div><dt>Failed</dt><dd>{failed:,}</dd></div></dl></div></section>
<dl class="metrics" aria-label="Run totals">{totals}</dl>{integrity}
<section class="panel"><div class="panel-head"><h2>Case results</h2></div>
<div class="filters"><label class="filter">Find a case or finding<input id="search" type="search" placeholder="Search cases"></label>
<label class="filter">Verdict<select id="verdict"><option value="">All verdicts</option><option>PASS</option><option>REVIEW</option><option>FAIL</option></select></label>
<label class="filter">Funding<select id="funding"><option value="">All cases</option><option value="funded">With funding</option>
<option value="unfunded">No funding</option></select></label></div>
<div class="scroll" tabindex="0" aria-label="Case results table"><table>
<thead><tr><th scope="col">Case</th><th scope="col">Verdict</th><th scope="col">Funded</th><th scope="col">Placements checked</th>
<th scope="col">Source IDs</th><th scope="col">Findings</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p id="empty" class="empty" hidden>No cases match these filters.</p>
<div class="table-footer"><output id="shown" aria-live="polite">{count:,} cases</output>
<div class="actions" id="pagination" hidden><button class="button" id="previous" type="button">Previous</button>
<span id="page"></span><button class="button" id="next" type="button">Next</button></div></div></section>
</main><script>{_SCRIPT}</script>{script}</body></html>
""")


def write_report_view(path: Path, source: Path, title: str, *, backdrop: bool) -> None:
    """Display the original downloadable Markdown in the dark dashboard shell."""
    stylesheet, background, script = backdrop_markup(backdrop)
    header = brand_bar(
        "dashboard.html", (("Back to dashboard", "dashboard.html"),), backdrop=backdrop,
    )
    contents = escape(source.read_text(encoding="utf-8"))
    with atomic_text(path) as stream:
        stream.write(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} | FundOrFlag</title>{stylesheet}<style>{BASE_STYLES}
.report{{padding:1.25rem 1.45rem}}.report pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.88rem;margin-bottom:0}}
</style></head><body>{background}{header}<main class="shell" id="main">
<section class="panel report"><div class="topbar"><h1>{escape(title)}</h1>
<a class="button" href="{escape(source.name)}" download>Download Markdown</a></div>
<pre>{contents}</pre></section></main>{script}</body></html>""")
