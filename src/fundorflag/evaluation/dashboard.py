"""Render a self-contained browser view of case findings."""

from html import escape
from pathlib import Path

from fundorflag.io.output import atomic_text

_STYLE = """
:root { font: 16px system-ui,sans-serif; color: #182d26; background: #eef3ee; }
* { box-sizing: border-box; }
body { margin: 0; }
header { background: #15342a; color: #f6fcf7; padding: 1.35rem max(1rem,calc((100% - 72rem)/2)); }
header p { color: #c8ddcf; }
h1,p { margin: 0; } header p { margin-top: .35rem; }
main { width: min(72rem,calc(100% - 2rem)); margin: 1.5rem auto 3rem; }
nav { display: flex; flex-wrap: wrap; gap: 1rem; margin-bottom: 1rem; }
a { color: #14563f; } a:focus-visible { outline: 2px solid #0b6849; }
dl { display: grid; grid-template-columns: repeat(auto-fit,minmax(8rem,1fr)); gap: .75rem; }
dl div,section { background: white; padding: .9rem; border: 1px solid #cbdace; border-radius: .65rem; }
dt { color: #3f5b50; } dd { margin: .25rem 0 0; font-size: 1.55rem; font-weight: 700; }
section { margin-top: 1rem; }
.filters { display: flex; flex-wrap: wrap; align-items: center; gap: .6rem; margin-bottom: .8rem; }
input,select { font: inherit; border: 1px solid #768f83; border-radius: .3rem; padding: .4rem; }
.scroll { overflow: auto; }
table { width: 100%; border-collapse: collapse; }
th,td { text-align: left; vertical-align: top; padding: .65rem; border-bottom: 1px solid #e2eae2; }
th { background: #f4f8f4; }
.pass { color: #176545; }.review { color: #684700; }.fail { color: #963325; }
.summary { font-weight: 700; }
ul { margin: 0; padding-left: 1.25rem; }
"""
_SCRIPT = """
const filter = document.querySelector('#search');
const status = document.querySelector('#verdict');
const rows = Array.from(document.querySelectorAll('tbody tr'));
function applyFilters() {
  const needle = filter.value.trim().toLowerCase();
  let selected = 0;
  for (const row of rows) {
    const visible = (!status.value || row.dataset.verdict === status.value)
      && (!needle || row.textContent.toLowerCase().includes(needle));
    row.hidden = !visible;
    if (visible) selected += 1;
  }
  document.querySelector('#shown').textContent = selected + ' of ' + rows.length + ' cases';
}
filter.addEventListener('input', applyFilters);
status.addEventListener('change', applyFilters);
applyFilters();
"""


def write_dashboard(path: Path, report, *, sample: bool, evidence_pages: dict[str, str] | None = None) -> None:
    split = "Sample run" if sample else "Scored development run"
    cards = (("Cases", len(report.verdicts)), ("Pass", report.counts.get("PASS", 0)),
             ("Review", report.counts.get("REVIEW", 0)), ("Fail", report.counts.get("FAIL", 0)))
    totals = "".join(f"<div><dt>{name}</dt><dd>{count}</dd></div>" for name, count in cards)
    integrity = ""
    if report.run_issues:
        items = "".join(f"<li>{escape(issue)}</li>" for issue in report.run_issues)
        integrity = f"<section><h2>Run integrity</h2><ul>{items}</ul></section>"

    rows = []
    evidence_pages = evidence_pages or {}
    for verdict in report.verdicts:
        findings = "".join(
            f"<li><strong>{escape(item.area)} · {escape(item.code)}</strong> {escape(item.detail)}</li>"
            for item in verdict.findings
        )
        detail = f"<ul>{findings}</ul>" if findings else "All automated checks passed."
        status = verdict.status
        label = escape(verdict.case_id)
        if page := evidence_pages.get(verdict.case_id):
            label = f'<a href="evidence/{escape(page)}">{label}</a>'
        rows.append(
            f'<tr data-verdict="{status}"><th scope="row">{label}</th>'
            f'<td class="{status.lower()} summary">{status}</td><td>{verdict.evidence_count}</td>'
            f"<td>{verdict.metric_count}</td><td>{verdict.allocation_count}</td><td>{detail}</td></tr>"
        )
    with atomic_text(path) as stream:
        stream.write(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>FundOrFlag Evaluation</title><style>{_STYLE}</style>
<header><h1>FundOrFlag Evaluation</h1><p>{split}</p></header>
<main><nav><a href="evaluation.md">Case report</a><a href="usage_report.md">Usage report</a></nav>
<dl>{totals}</dl>{integrity}
<section><p>Open a case to inspect its decisions and source records.</p><div class="filters"><label for="search">Find a case or finding</label><input id="search" type="search">
<label for="verdict">Verdict</label><select id="verdict"><option value="">All</option>
<option>PASS</option><option>REVIEW</option><option>FAIL</option></select>
<output id="shown" aria-live="polite"></output></div>
<div class="scroll"><table><thead><tr><th>Case</th><th>Verdict</th><th>Evidence IDs</th>
<th>Placements checked</th><th>Funded</th><th>Findings</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
</section></main><script>{_SCRIPT}</script></html>
""")
