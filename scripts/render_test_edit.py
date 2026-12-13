"""Export the first opening test for the selected case as an MP4."""

import argparse
import csv
import json
import os
from pathlib import Path
from subprocess import CalledProcessError

from fundorflag.features.creative_render import render_opening_test


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=os.getenv("FUNDORFLAG_DATASET"))
    parser.add_argument("--csv", type=Path, default=Path("output/samples/output.csv"))
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.dataset is None:
        parser.error("Set FUNDORFLAG_DATASET or pass --dataset.")
    try:
        with args.csv.open(encoding="utf-8", newline="") as stream:
            case = next((row for row in csv.DictReader(stream) if row["case_id"] == args.case), None)
        if not case:
            raise ValueError(f"No CSV row for {args.case}.")
        recommendations = json.loads(case["creative_recommendations_json"])
        proposal = next((item for item in recommendations if item["kind"] == "opening_test"), None)
        if not proposal:
            raise ValueError(f"No opening test available for {args.case}.")
        path = render_opening_test(args.dataset, proposal, args.output)
    except (ValueError, KeyError, OSError, CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Rendered {path}")


if __name__ == "__main__":
    main()
