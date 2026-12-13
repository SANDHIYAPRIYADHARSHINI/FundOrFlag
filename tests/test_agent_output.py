"""Validate output generation and the optional Responses API transport."""

import csv
import io
import json
import os
import unittest
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from unittest.mock import patch

from fundorflag.agent import run_case
from fundorflag.agent.batch import run_batch
from fundorflag.agent.model import ModelResult, ResponsesModel
from fundorflag.io import COLUMNS, validate_row, write_output
from fundorflag.tools import Dataset


def example_row() -> dict:
    placement = {"ad_variant_id": "ad_1", "scope": {"scope_id": "scope_a"}}
    return {
        "case_id": "case_a",
        "allocations_json": [placement | {"allocation_usd": 55}],
        "unallocated_budget_usd": "5.00",
        "decision_metrics_json": [placement | {
            "primary": {"name": "cost_per_outcome", "value": 4, "unit": "USD", "status": "confirmed"},
            "secondary": {
                "name": "return_rate", "value": 0, "unit": "percent", "status": "confirmed",
                "operator": "<=", "limit": 8, "meets_limit": True,
            },
        }],
        "creative_recommendations_json": [],
        "comparisons_json": [],
        "evidence_refs_json": [{"source_id": "case_a", "detail": "Request conditions."}],
        "rationale": "Fund the eligible placement and hold the balance.",
    }


class OutputTests(unittest.TestCase):
    def test_schema_rejects_invalid_funding_and_analysis(self):
        row = example_row()
        validate_row(row, Decimal(60))
        row["decision_metrics_json"][0]["secondary"]["meets_limit"] = None
        with self.assertRaisesRegex(ValueError, "verified secondary metric"):
            validate_row(row, Decimal(60))

        row = example_row()
        row["comparisons_json"] = [{
            "status": "analyzed", "comparison_id": "ab-test_1",
            "arms": ["arm_a", "arm_b"], "varied": [], "held_fixed": [],
        }]
        with self.assertRaisesRegex(ValueError, "finding"):
            validate_row(row, Decimal(60))

    def test_writer_is_atomic_on_invalid_rows(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "output.csv"
            row = example_row()
            write_output(output, [row], {"case_a": Decimal(60)})
            original = output.read_bytes()
            self.assertNotIn(b"\r", original)
            with output.open(encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(tuple(reader.fieldnames), COLUMNS)
                written = next(reader)
            self.assertEqual(written["creative_recommendations_json"], "[]")
            self.assertEqual(json.loads(written["allocations_json"]), row["allocations_json"])

            row["unallocated_budget_usd"] = "4.00"
            with self.assertRaisesRegex(ValueError, "do not reconcile"):
                write_output(output, [row], {"case_a": Decimal(60)})
            with self.assertRaisesRegex(ValueError, "exactly one row"):
                write_output(output, [row, row], {"case_a": Decimal(60), "case_b": Decimal(60)})
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual([path.name for path in output.parent.iterdir()], ["output.csv"])


class ModelTests(unittest.TestCase):
    def test_response_extracts_text_and_measures_actual_usage(self):
        fake_response = {
            "status": "completed",
            "model": "model-snapshot",
            "output": [
                {"type": "reasoning"},
                {"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": "The eligible placement has settled evidence."}
                ]},
            ],
            "usage": {"input_tokens": 100, "output_tokens": 25},
        }
        model = ResponsesModel("model-alias", "test-value", Decimal(2), Decimal(8))
        with patch("fundorflag.agent.model.urlopen", return_value=io.BytesIO(json.dumps(fake_response).encode())) as call:
            result = model.explain("case_a", {"goal_and_decision": "Fund the verified placement."})
        self.assertEqual(result.text, "The eligible placement has settled evidence.")
        self.assertEqual(result.usage["model"], "model-snapshot")
        self.assertEqual(result.usage["input_tokens"], 100)
        self.assertEqual(result.usage["output_tokens"], 25)
        self.assertEqual(Decimal(result.usage["estimated_cost_usd"]), Decimal("0.0004"))
        payload = json.loads(call.call_args.args[0].data)
        self.assertFalse(payload["store"])
        self.assertNotIn("test-value", json.dumps(result.usage))

    def test_transport_failure_records_unknown_usage_without_exposing_error_body(self):
        model = ResponsesModel("model-alias", "test-value")
        error = HTTPError("https://example.invalid", 429, "request limited", {}, io.BytesIO(b"private"))
        with patch("fundorflag.agent.model.urlopen", side_effect=error):
            result = model.explain("case_a", {})
        self.assertFalse(result.text)
        self.assertEqual(result.usage["failure"], "http_429")
        self.assertIsNone(result.usage["input_tokens"])
        self.assertNotIn("private", json.dumps(result.usage))


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class SampleRunTests(unittest.TestCase):
    def test_model_output_cannot_change_budget_or_add_unsupported_numbers(self):
        with Dataset(os.environ["FUNDORFLAG_DATASET"]) as dataset:
            tools = dataset.case("case_01", sample=True)
            offline = run_case(tools)
            model = ResponsesModel("model-alias", "test-value")
            with patch.object(ResponsesModel, "explain", return_value=ModelResult("Spend 999 extra.", {})):
                rejected = run_case(tools, model)
            self.assertEqual(rejected.row, offline.row)
            self.assertEqual(rejected.trace["explanation_mode"], "deterministic_fallback")
            summary = "The approved placements have settled qualifying outcomes."
            with patch.object(ResponsesModel, "explain", return_value=ModelResult(summary, {})):
                accepted = run_case(tools, model)
            self.assertEqual(accepted.trace["explanation_mode"], "model_assisted")
            self.assertEqual(accepted.row, offline.row | {"rationale": offline.row["rationale"] + " " + summary})

    def test_sample_export_and_traces_have_exact_case_coverage(self):
        dataset = Path(os.environ["FUNDORFLAG_DATASET"])
        with TemporaryDirectory() as directory:
            output = Path(directory)
            manifest = run_batch(dataset, output, sample=True)
            self.assertEqual(manifest["requests"], 37)
            self.assertEqual(manifest["model_calls"], 0)
            self.assertEqual(manifest["output_sha256"], sha256((output / "output.csv").read_bytes()).hexdigest())
            with (output / "output.csv").open(encoding="utf-8", newline="") as stream:
                rows = {row["case_id"]: row for row in csv.DictReader(stream)}
            with (dataset / "sample_marketing_requests.csv").open(encoding="utf-8-sig", newline="") as stream:
                requests = {row["case_id"]: row for row in csv.DictReader(stream)}
            self.assertEqual(rows.keys(), requests.keys())
            for id_, row in rows.items():
                for key in COLUMNS:
                    if key.endswith("_json"):
                        row[key] = json.loads(row[key])
                validate_row(row, Decimal(requests[id_]["budget_usd"]))
            traces = [json.loads(line) for line in (output / "case_traces.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual({trace["case_id"] for trace in traces}, rows.keys())
            self.assertTrue(all(trace["verified"] and trace["explanation_mode"] == "deterministic" for trace in traces))
            self.assertEqual((output / "model_usage.jsonl").read_bytes(), b"")
            self.assertEqual(rows["case_01"]["comparisons_json"][0]["comparison_id"], "ab-test_01")


if __name__ == "__main__":
    unittest.main()
