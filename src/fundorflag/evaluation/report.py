"""Audit a generated run and write case verdicts and usage to Markdown."""

import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

from fundorflag.features.evidence_explorer import write_case_evidence
from fundorflag.io.output import atomic_text
from fundorflag.io.schema import COLUMNS, VALIDATORS
from fundorflag.tools import Dataset

from .checks import Finding, Verdict, evaluate_case
from .dashboard import write_dashboard, write_report_view
from fundorflag.io.dashboard_style import stage_backdrop


@dataclass(frozen=True, slots=True)
class RunEvaluation:
    verdicts: tuple[Verdict, ...]
    run_issues: tuple[str, ...]

    @property
    def counts(self) -> dict[str, int]:
        return dict(Counter(item.status for item in self.verdicts))


def _text(value: object) -> str:
    return " ".join(str(value).split()).replace("|", r"\|").replace("<", "&lt;").replace(">", "&gt;")


def _indexed(items: list[dict]) -> tuple[dict[str, dict], set[str]]:
    items_by_case = {}
    duplicates = set()
    for item in items:
        case_id = item.get("case_id")
        if isinstance(case_id, str):
            if case_id in items_by_case:
                duplicates.add(case_id)
            items_by_case[case_id] = item
    return items_by_case, duplicates


def _reject_constant(value: str):
    raise ValueError(f"Invalid JSON numeric constant: {value}")


def _read_jsonl(path: Path, issues: list[str]) -> list[dict]:
    rows = []
    try:
        with path.open(encoding="utf-8") as stream:
            for line_no, line in enumerate(stream, start=1):
                try:
                    row = json.loads(line, parse_constant=_reject_constant)
                    if not isinstance(row, dict) or not isinstance(row.get("case_id"), str):
                        raise ValueError
                    rows.append(row)
                except ValueError:
                    issues.append(f"{path.name} line {line_no} is not a case record.")
    except (OSError, UnicodeError):
        issues.append(f"Could not read {path.name}.")
    return rows


_JSON_TOKENS = re.compile(r'(?:"[^"\\]*(?:\\.[^"\\]*)*")|\s+')


def _read_csv(path: Path, issues: list[str]) -> list[dict]:
    try:
        raw = path.read_bytes()
        if b"\r" in raw:
            issues.append("CSV contains non-LF line endings.")
        if raw.startswith(b"\xef\xbb\xbf"):
            issues.append("CSV has a UTF-8 byte-order mark before the published header.")
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            if tuple(reader.fieldnames or ()) != COLUMNS:
                issues.append("CSV header differs from the published eight-column order.")
            return list(reader)
    except (OSError, UnicodeError, csv.Error):
        issues.append("Could not parse output.csv.")
        return []


def _manifest(run_dir: Path, sample: bool, count: int, usage_count: int, issues: list[str]) -> dict:
    try:
        data = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError):
        issues.append("Could not read the run manifest.")
        return {}
    if data.get("dataset_split") != ("sample" if sample else "scored") or data.get("requests") != count:
        issues.append("The manifest request count or split differs from the selected dataset.")
    if data.get("model_calls") != usage_count:
        issues.append("The manifest model call count differs from the usage log.")
    for name, key in (
        ("output.csv", "output_sha256"), ("case_traces.jsonl", "trace_sha256"),
        ("model_usage.jsonl", "usage_sha256"),
    ):
        try:
            digest = sha256((run_dir / name).read_bytes()).hexdigest()
            if data.get(key) != digest:
                issues.append(f"{name} does not match its run manifest checksum.")
        except OSError:
            issues.append(f"Could not verify the checksum of {name}.")
    return data


def _write_verdicts(path: Path, report: RunEvaluation, sample: bool) -> None:
    counts = report.counts
    title = "Sample" if sample else "Scored development"
    with atomic_text(path) as stream:
        stream.write(f"# {title} evaluation\n\n")
        stream.write(
            f"{len(report.verdicts)} cases. {counts.get('PASS', 0)} pass, "
            f"{counts.get('REVIEW', 0)} need review, and {counts.get('FAIL', 0)} fail.\n\n"
        )
        stream.write(
            "Each row checks the CSV and case trace against the dataset available at the request cutoff. "
            "A review identifies missing requested content or a claim requiring interpretation. "
            "A failure indicates a detected evidence, reasoning, or decision violation.\n\n"
        )
        if report.run_issues:
            stream.write("## Run integrity\n\n")
            for issue in report.run_issues:
                stream.write(f"- {_text(issue)}\n")
            stream.write("\n")
        stream.write("| Case | Verdict | Evidence IDs | Placements checked | Funded | Findings |\n")
        stream.write("| --- | --- | ---: | ---: | ---: | --- |\n")
        for case in report.verdicts:
            reasons = "<br>".join(
                f"{item.area} / {item.code} — {_text(item.detail)}" for item in case.findings
            ) or "Source metrics, trace, eligibility, spend ceilings, secondary limit, and budget passed."
            stream.write(
                f"| {_text(case.case_id)} | {case.status} | {case.evidence_count} | "
                f"{case.metric_count} | {case.allocation_count} | {reasons} |\n"
            )


def _tokens(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _cost(value) -> Decimal | None:
    try:
        cost = Decimal(str(value))
        return cost if cost.is_finite() and cost >= 0 else None
    except InvalidOperation:
        return None


def _usage_stats(calls: list[dict]) -> dict:
    input_tokens = [_tokens(call.get("input_tokens")) for call in calls]
    output_tokens = [_tokens(call.get("output_tokens")) for call in calls]
    cost = [_cost(call.get("estimated_cost_usd")) for call in calls]
    return {
        "calls": len(calls),
        "input": sum(value for value in input_tokens if value is not None),
        "output": sum(value for value in output_tokens if value is not None),
        "cost": sum((value for value in cost if value is not None), Decimal(0)),
        "missing_input": input_tokens.count(None),
        "missing_output": output_tokens.count(None),
        "missing_cost": cost.count(None),
    }


def _usage_cell(value, missing: int) -> str:
    return f"{value} known ({missing} unreported)" if missing else str(value)


def _write_usage(path: Path, usage: list[dict], requests: int, manifest: dict) -> None:
    groups = defaultdict(list)
    for call in usage:
        groups[str(call.get("provider", "unknown")), str(call.get("model", "unknown"))].append(call)
    stats = _usage_stats(usage)
    token_total = stats["input"] + stats["output"]
    unknown_tokens = stats["missing_input"] or stats["missing_output"]
    complete_log = manifest.get("model_calls") == len(usage)
    if not complete_log:
        average_tokens, average_cost = "unknown", "unknown"
    else:
        average_tokens = "unknown" if unknown_tokens or not requests else f"{Decimal(token_total) / requests:.2f}"
        average_cost = "unknown" if stats["missing_cost"] or not requests else f"{stats['cost'] / requests:.8f}"
    with atomic_text(path) as stream:
        stream.write("# Usage report\n\n")
        stream.write(f"Dataset split: {_text(manifest.get('dataset_split', 'unknown'))}  \n")
        stream.write(f"Mode: {_text(manifest.get('mode', 'unknown'))}  \n")
        stream.write(f"CSV SHA-256: {_text(manifest.get('output_sha256', 'unknown'))}\n\n")
        if not usage and complete_log:
            stream.write("This run made no model calls. All explanations came from the deterministic agent.\n\n")
        if not complete_log:
            stream.write("The usage log count differs from the run manifest. Totals below reflect available records.\n\n")
        stream.write("| Provider | Model | Calls | Input tokens | Output tokens | Estimated cost (USD) |\n")
        stream.write("| --- | --- | ---: | ---: | ---: | ---: |\n")
        for (provider, model), calls in sorted(groups.items()):
            entry = _usage_stats(calls)
            stream.write(
                f"| {_text(provider)} | {_text(model)} | {entry['calls']} | "
                f"{_usage_cell(entry['input'], entry['missing_input'])} | "
                f"{_usage_cell(entry['output'], entry['missing_output'])} | "
                f"{_usage_cell(entry['cost'], entry['missing_cost'])} |\n"
            )
        stream.write(
            f"| **Total** | | {stats['calls']} | {_usage_cell(stats['input'], stats['missing_input'])} | "
            f"{_usage_cell(stats['output'], stats['missing_output'])} | "
            f"{_usage_cell(stats['cost'], stats['missing_cost'])} |\n\n"
        )
        qualifier = " known, with unreported counts" if unknown_tokens or not complete_log else ""
        stream.write(f"- Requests: {requests}\n- Total tokens: {token_total}{qualifier}\n")
        stream.write(f"- Average tokens per request: {average_tokens}\n")
        stream.write(f"- Estimated cost per request (USD): {average_cost}\n")


def evaluate_run(dataset_dir: Path, run_dir: Path, *, sample: bool) -> RunEvaluation:
    """Evaluate every expected request, including missing or duplicate cases."""
    run_dir = run_dir.resolve()
    dataset_dir = dataset_dir.resolve()
    if run_dir.is_relative_to(dataset_dir):
        raise ValueError("Choose a run directory outside the supplied dataset.")
    issues = []
    raw_rows = _read_csv(run_dir / "output.csv", issues)
    rows, duplicate_rows = _indexed(raw_rows)
    traces, duplicate_traces = _indexed(_read_jsonl(run_dir / "case_traces.jsonl", issues))
    usage = _read_jsonl(run_dir / "model_usage.jsonl", issues)

    verdicts = []
    evidence_pages = {}
    evaluation_dir = run_dir / "evaluation"
    backdrop = stage_backdrop(evaluation_dir)
    with Dataset(dataset_dir) as dataset:
        requests = dataset.requests(sample=sample)
        case_ids = {request.case_id for request in requests}
        manifest = _manifest(run_dir, sample, len(requests), len(usage), issues)
        if manifest.get("mode") == "deterministic" and usage:
            issues.append("A deterministic run has unexpected model-call records.")
        for label, data in (("CSV", rows), ("traces", traces), ("usage log", {item["case_id"] for item in usage})):
            extras = sorted(set(data) - case_ids)
            if extras:
                issues.append(f"Unexpected cases in {label}: {', '.join(extras)}.")
        for request in requests:
            id_ = request.case_id
            if id_ not in rows or id_ in duplicate_rows or id_ in duplicate_traces:
                if id_ not in rows:
                    reason = "No CSV row for this request."
                elif id_ in duplicate_rows:
                    reason = "Multiple CSV rows for this request."
                else:
                    reason = "Multiple traces for this request."
                verdicts.append(Verdict(id_, (Finding("Decision", "case_coverage", reason),)))
                continue
            try:
                export = {
                    key: json.loads(value, parse_constant=_reject_constant) if key in VALIDATORS else value
                    for key, value in rows[id_].items()
                }
            except (ValueError, TypeError):
                verdicts.append(Verdict(id_, (Finding("Decision", "invalid_json", "Could not parse the case JSON fields."),)))
                continue
            tools = dataset.case(id_, sample=sample, include_peers=True)
            trace = traces.get(id_)
            verdict = evaluate_case(tools, export, trace)
            cells = (rows[id_][key] for key in VALIDATORS if key in rows[id_])
            if any(cell and any(token.isspace() for token in _JSON_TOKENS.findall(cell)) for cell in cells):
                findings = verdict.findings + (Finding("Decision", "noncompact_json", "JSON cells must be compact and single-line."),)
                verdict = Verdict(id_, findings, verdict.evidence_count, verdict.metric_count, verdict.allocation_count)
            verdicts.append(verdict)
            if verdict.status != "FAIL" and not issues:
                evidence_pages[id_] = write_case_evidence(
                    evaluation_dir / "evidence", tools, export, trace, backdrop=backdrop,
                )

    result = RunEvaluation(tuple(verdicts), tuple(issues))
    _write_verdicts(evaluation_dir / "evaluation.md", result, sample)
    _write_usage(evaluation_dir / "usage_report.md", usage, len(requests), manifest)
    write_dashboard(evaluation_dir / "dashboard.html", result, sample=sample,
                    evidence_pages=evidence_pages, backdrop=backdrop)
    for name, title in (("evaluation", "Case report"), ("usage_report", "Usage report")):
        write_report_view(evaluation_dir / f"{name}.html", evaluation_dir / f"{name}.md",
                          title, backdrop=backdrop)
    return result
