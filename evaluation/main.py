"""Audit a FundOrFlag run and write verdicts and usage reports."""

import argparse
import os
from pathlib import Path

from fundorflag.evaluation import evaluate_run


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=os.getenv("FUNDORFLAG_DATASET"))
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--split", choices=("sample", "scored"), required=True)
    args = parser.parse_args()
    if args.dataset is None:
        parser.error("Set FUNDORFLAG_DATASET or pass --dataset.")
    try:
        result = evaluate_run(args.dataset, args.run_dir, sample=args.split == "sample")
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")
    counts = result.counts
    print(
        f"Evaluated {len(result.verdicts)} cases: {counts.get('PASS', 0)} pass, "
        f"{counts.get('REVIEW', 0)} need review, {counts.get('FAIL', 0)} fail."
    )
    if result.run_issues or counts.get("FAIL", 0):
        parser.exit(1, f"See {args.run_dir / 'evaluation' / 'evaluation.md'} for findings.\n")


if __name__ == "__main__":
    main()
