"""Run the 37 sample requests and write the validated output CSV."""

import argparse
import os
from pathlib import Path

from fundorflag.agent.batch import run_batch
from fundorflag.agent.model import ResponsesModel


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=os.getenv("FUNDORFLAG_DATASET"))
    parser.add_argument("--output-dir", type=Path, default=Path("output/samples"))
    parser.add_argument("--mode", choices=("offline", "openai"), default="offline")
    args = parser.parse_args()
    if args.dataset is None:
        parser.error("Set FUNDORFLAG_DATASET or pass --dataset.")
    try:
        model = ResponsesModel.from_environment() if args.mode == "openai" else None
        run = run_batch(args.dataset, args.output_dir, sample=True, model=model)
    except (ValueError, FileNotFoundError) as error:
        parser.exit(1, f"{error}\n")
    print(
        f"Wrote {run['requests']} sample decisions to {args.output_dir / 'output.csv'} "
        f"with {run['model_calls']} model calls."
    )


if __name__ == "__main__":
    main()
