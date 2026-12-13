"""Generate a complete CSV and matched trace files for a request batch."""

from hashlib import sha256
from pathlib import Path

from fundorflag.features.creative import needs_peer_creative
from fundorflag.io.output import atomic_text, compact_json, write_jsonl, write_output
from fundorflag.tools import Dataset

from .model import ResponsesModel
from .plan import run_case


def run_batch(
    dataset_path: Path,
    output_dir: Path,
    *,
    sample: bool,
    model: ResponsesModel | None = None,
) -> dict:
    dataset_path = dataset_path.resolve()
    output_dir = output_dir.resolve()
    if output_dir.is_relative_to(dataset_path):
        raise ValueError("Choose an output directory outside the supplied dataset.")

    with Dataset(dataset_path) as data:
        requests = data.requests(sample=sample)
        results = [
            run_case(data.case(
                request.case_id, sample=sample, include_peers=needs_peer_creative(request.question)
            ), model)
            for request in requests
        ]

    csv_path = output_dir / "output.csv"
    traces = [result.trace for result in results]
    usage = [result.model_usage for result in results if result.model_usage is not None]
    write_output(csv_path, [result.row for result in results], {r.case_id: r.budget_usd for r in requests})
    write_jsonl(output_dir / "case_traces.jsonl", traces)
    write_jsonl(output_dir / "model_usage.jsonl", usage)
    manifest = {
        "dataset_split": "sample" if sample else "scored",
        "requests": len(requests),
        "mode": "openai" if model is not None else "deterministic",
        "model_calls": len(usage),
        "model_assisted_cases": sum(trace["explanation_mode"] == "model_assisted" for trace in traces),
        "model_fallback_cases": sum(trace["explanation_mode"] == "deterministic_fallback" for trace in traces),
        "output_sha256": sha256(csv_path.read_bytes()).hexdigest(),
        "trace_sha256": sha256((output_dir / "case_traces.jsonl").read_bytes()).hexdigest(),
        "usage_sha256": sha256((output_dir / "model_usage.jsonl").read_bytes()).hexdigest(),
    }
    with atomic_text(output_dir / "run.json") as stream:
        stream.write(compact_json(manifest) + "\n")
    return manifest
