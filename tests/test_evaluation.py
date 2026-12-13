"""Stress the evaluator with misleading evidence, plans, and run artifacts."""

import csv
import os
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from fundorflag.agent import run_case
from fundorflag.agent.batch import run_batch
from fundorflag.engine import Allocation
from fundorflag.evaluation import evaluate_case, evaluate_run
from fundorflag.evaluation.checks import _request_cap_finding
from fundorflag.evaluation.report import _write_usage
from fundorflag.tools import Dataset
from fundorflag.tools.requests import Request


class ReportTests(unittest.TestCase):
    def test_usage_aggregates_models_and_preserves_unknown_values(self):
        with TemporaryDirectory() as folder:
            destination = Path(folder) / "usage_report.md"
            calls = [
                {"provider": "provider_a", "model": "model_a", "input_tokens": 40, "output_tokens": 10,
                 "estimated_cost_usd": "0.0002"},
                {"provider": "provider_b", "model": "model_b", "input_tokens": 50, "output_tokens": 20,
                 "estimated_cost_usd": "0.0004"},
            ]
            run = {"mode": "live", "dataset_split": "scored", "model_calls": 2}
            _write_usage(destination, calls, 2, run)
            text = destination.read_text(encoding="utf-8")
            self.assertIn("| provider_a | model_a | 1 | 40 | 10 | 0.0002 |", text)
            self.assertIn("| provider_b | model_b | 1 | 50 | 20 | 0.0004 |", text)
            self.assertIn("Total tokens: 120", text)
            self.assertIn("Average tokens per request: 60.00", text)
            self.assertIn("Estimated cost per request (USD): 0.00030000", text)

            calls[0].update(input_tokens=None, estimated_cost_usd=None)
            _write_usage(destination, calls, 2, run)
            text = destination.read_text(encoding="utf-8")
            self.assertIn("50 known (1 unreported)", text)
            self.assertIn("Average tokens per request: unknown", text)
            self.assertIn("Estimated cost per request (USD): unknown", text)

    def test_uses_only_the_current_shared_cap_across_ad_variants(self):
        request = Request(
            case_id="case_fixture", campaign_id="fixture", as_of=date(2026, 1, 10),
            decision_deadline=None, budget_usd=Decimal(150), objective="cost_per_outcome",
            success_event="order", outcome_value_usd=None, incentive_cost_usd=None,
            secondary_metric="returns", secondary_operator="<=", secondary_limit_pct=Decimal(8),
            question=(
                "The shared cap covers ad_1 and ad_2 together. "
                "The shared cap published and effective on 2026-01-02 was $130. "
                "The shared cap published and effective on 2026-01-09 is $100. "
                "The shared cap published and effective on 2026-01-11 is $150."
            ),
        )
        allocations = (
            Allocation("ad_1", "scope_A", Decimal(60)),
            Allocation("ad_2", "scope_B", Decimal(55)),
        )
        finding = _request_cap_finding(request, allocations)
        self.assertEqual(finding.code, "request_shared_cap")
        self.assertIn("100", finding.detail)
        at_limit = (allocations[0], replace(allocations[1], amount_usd=Decimal(40)))
        self.assertIsNone(_request_cap_finding(request, at_limit))


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class EvaluationStressTests(unittest.TestCase):
    def setUp(self):
        self.dataset_path = Path(os.environ["FUNDORFLAG_DATASET"])
        self.dataset = self.enterContext(Dataset(self.dataset_path))
        self.tools = self.dataset.case("case_01", sample=True)
        self.output = run_case(self.tools)

    def test_rejects_a_real_report_after_cutoff_and_wrong_brief(self):
        path = (self.dataset.root / "secondary_reports.sqlite").as_uri()
        ids = [row["delivery_id"] for row in self.tools.deliveries()]
        with closing(sqlite3.connect(f"{path}?mode=ro", uri=True)) as db:
            future = db.execute(
                f"SELECT report_id FROM secondary_reports WHERE reported_on > ? AND delivery_id IN ({','.join('?' for _ in ids)})",
                (self.tools.request.as_of.isoformat(), *ids),
            ).fetchone()[0]
        row = self.output.row
        row["evidence_refs_json"].append({"source_id": future, "detail": "Future reported metric."})
        trace = self.output.trace
        trace["evidence_ids"].append(future)
        trace["brief_path"] = "campaign_briefs/wrong-client.md"
        verdict = evaluate_case(self.tools, row, trace)
        self.assertEqual(verdict.status, "FAIL")
        self.assertTrue({"unavailable_source", "wrong_brief"} <= {item.code for item in verdict.findings})

    def test_rejects_forged_metrics_and_balanced_overspend(self):
        row = self.output.row
        line = row["allocations_json"][0]
        line["allocation_usd"] += 1
        row["unallocated_budget_usd"] = "14.00"
        row["decision_metrics_json"][0]["primary"]["value"] = 799
        trace = self.output.trace | {"unallocated_budget_usd": "14.00"}
        verdict = evaluate_case(self.tools, row, trace)
        codes = {item.code for item in verdict.findings}
        self.assertEqual(verdict.status, "FAIL")
        self.assertTrue({"metric_mismatch", "scope_spend_cap"} <= codes)

    def test_rejects_forged_arm_metrics_and_confounded_credit(self):
        tools = self.dataset.case("case_32", sample=True)
        output = run_case(tools)
        comparison = output.row["comparisons_json"][0]
        comparison["arm_results"][0]["metrics"][0]["primary"]["value"] = 999
        comparison["finding"] += " Cup framing caused the lift of 999 pickups."
        verdict = evaluate_case(tools, output.row, output.trace)
        codes = {item.code for item in verdict.findings}
        self.assertEqual(verdict.status, "FAIL")
        self.assertTrue({"arm_metric_mismatch", "confounded_causal_claim", "unsupported_comparison_number"} <= codes)

    def test_rejects_understated_test_cost_and_incorrect_budget_fit(self):
        tools = self.dataset.case("case_637", sample=True)
        output = run_case(tools)
        output.row["comparisons_json"].append({
            "status": "proposed", "comparison_id": None,
            "arms": ["current message", "verification reminder"],
            "varied": ["verification sentence"], "held_fixed": ["audience", "placement", "offer"],
            "decision_rule": "Switch after verified completions improve and verification failures stay within the limit.",
            "estimated_cost_usd": 20, "available_for_test_usd": 150, "fits_budget": True,
        })
        verdict = evaluate_case(tools, output.row, output.trace)
        self.assertTrue({"test_cost", "test_budget"} <= {item.code for item in verdict.findings})

    def test_missing_and_duplicate_cases_get_one_verdict_each(self):
        with TemporaryDirectory() as folder:
            output = Path(folder)
            run_batch(self.dataset_path, output, sample=True)
            csv_path = output / "output.csv"
            with csv_path.open(encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream)
                rows = list(reader)
                fields = reader.fieldnames
            missing = rows.pop(0)["case_id"]
            duplicate = rows[0]["case_id"]
            with csv_path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows + [rows[0]])
            report = evaluate_run(self.dataset_path, output, sample=True)
            verdicts = {verdict.case_id: verdict for verdict in report.verdicts}
            self.assertEqual(len(verdicts), len(report.verdicts))
            self.assertEqual(len(verdicts), 37)
            self.assertEqual(verdicts[missing].status, "FAIL")
            self.assertEqual(verdicts[duplicate].status, "FAIL")
            self.assertTrue(any("output.csv does not match" in issue for issue in report.run_issues))
            dashboard = (output / "evaluation" / "dashboard.html").read_text(encoding="utf-8")
            self.assertEqual(dashboard.count("<tr data-verdict="), 37)
            self.assertIn('data-verdict="FAIL"', dashboard)


if __name__ == "__main__":
    unittest.main()
