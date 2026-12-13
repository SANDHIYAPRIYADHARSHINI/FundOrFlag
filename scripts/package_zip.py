"""Generate, evaluate, and package a clean HackerRank submission."""

import argparse
import os
import shutil
from pathlib import Path
from tempfile import mkdtemp
from zipfile import ZIP_DEFLATED, ZipFile

from fundorflag.agent.batch import run_batch
from fundorflag.evaluation import evaluate_run

_ROOT = Path(__file__).resolve().parents[1]
_TOP_FILES = (".env.example", "LICENSE", "README.md", "main.py", "pyproject.toml")
_RUN_FILES = ("case_traces.jsonl", "model_usage.jsonl", "run.json")
_REPORT_FILES = ("evaluation.md", "usage_report.md")
_SCRIPT_FILES = ("run_all.py", "run_sample.py", "render_test_edit.py")


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def _stage_code(stage: Path, run_dir: Path) -> None:
    for relative in _TOP_FILES:
        _copy(_ROOT / relative, stage / relative)
    for name in _SCRIPT_FILES:
        _copy(_ROOT / "scripts" / name, stage / "scripts" / name)
    _copy(_ROOT / "evaluation" / "main.py", stage / "evaluation" / "main.py")
    for name in _REPORT_FILES:
        _copy(run_dir / "evaluation" / name, stage / "evaluation" / name)
    for name in _RUN_FILES:
        _copy(run_dir / name, stage / "traces" / name)
    for path in sorted((_ROOT / "src" / "fundorflag").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix in {".py", ".json"}:
            _copy(path, stage / path.relative_to(_ROOT))
    for path in sorted((_ROOT / "reference").glob("*.md")):
        _copy(path, stage / path.relative_to(_ROOT))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=os.getenv("FUNDORFLAG_DATASET"))
    parser.add_argument("--destination", type=Path, default=_ROOT)
    args = parser.parse_args()
    if args.dataset is None:
        parser.error("Set FUNDORFLAG_DATASET or pass --dataset.")
    dataset = args.dataset.resolve()
    destination = args.destination.resolve()
    if destination.is_relative_to(dataset):
        parser.error("Choose a destination outside the supplied dataset.")
    stage_root = _ROOT / "submission-stage"
    stage_root.mkdir(exist_ok=True)
    workspace = Path(mkdtemp(prefix="release-", dir=stage_root))
    run_dir = workspace / "scored"
    run = run_batch(dataset, run_dir, sample=False)
    report = evaluate_run(dataset, run_dir, sample=False)
    if run["requests"] != 500 or report.run_issues or report.counts.get("PASS", 0) != 500:
        parser.exit(1, f"Review {run_dir / 'evaluation' / 'evaluation.md'} before packaging.\n")

    stage = workspace / "code"
    _stage_code(stage, run_dir)
    archive = workspace / "code.zip"
    files = sorted(path for path in stage.rglob("*") if path.is_file())
    expected = {path.relative_to(stage).as_posix() for path in files}
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as output:
        for path in files:
            output.write(path, path.relative_to(stage).as_posix())
    with ZipFile(archive) as output:
        if set(output.namelist()) != expected or output.testzip() is not None:
            parser.exit(1, "The staged code archive failed verification.\n")

    destination.mkdir(parents=True, exist_ok=True)
    # Publish outputs from this run exactly as generated.
    for source, name in ((archive, "code.zip"), (run_dir / "output.csv", "output.csv")):
        pending = destination / f".{name}.tmp"
        _copy(source, pending)
        pending.replace(destination / name)
    print(f"Packaged {len(files)} code entries and {len(report.verdicts)} passing scored decisions.")
    print(f"Run and staging files: {workspace}")


if __name__ == "__main__":
    main()
