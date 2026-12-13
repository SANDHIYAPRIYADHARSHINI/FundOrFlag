"""Command-line launchers for the sample and scored runs."""

import argparse
import os
from pathlib import Path

from .batch import run_batch
from .model import ResponsesModel


def run_command(*, sample: bool) -> None:
    split = "sample" if sample else "scored"
    parser = argparse.ArgumentParser(description=f"Generate validated {split} plans and traces.")
    parser.add_argument("--dataset", type=Path, default=os.getenv("FUNDORFLAG_DATASET"))
    parser.add_argument("--output-dir", type=Path, default=Path("output") / ("samples" if sample else "scored"))
    parser.add_argument("--mode", choices=("offline", "openai"), default="offline")
    args = parser.parse_args()
    if args.dataset is None:
        parser.error("Set FUNDORFLAG_DATASET or pass --dataset.")
    try:
        model = ResponsesModel.from_environment() if args.mode == "openai" else None
        run = run_batch(args.dataset, args.output_dir, sample=sample, model=model)
    except (ValueError, FileNotFoundError) as error:
        parser.exit(1, f"{error}\n")
    print(
        f"Wrote {run['requests']} {split} decisions to {args.output_dir / 'output.csv'} "
        f"with {run['model_calls']} model calls."
    )
