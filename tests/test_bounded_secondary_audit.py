"""Test authorization on both sides of the fixed-cohort routing limit."""

import os
import unittest
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal

from fundorflag.agent import run_case
from fundorflag.engine import build_plan
from fundorflag.engine.models import Allocation
from fundorflag.evaluation import evaluate_case
from fundorflag.tools import CaseTools, Dataset
from fundorflag.verifier import verify_plan


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class BoundedRoutingTests(unittest.TestCase):
    def setUp(self):
        self.dataset = self.enterContext(Dataset(os.environ["FUNDORFLAG_DATASET"]))

    def test_funds_the_spanish_variant_only_when_the_upper_bound_passes(self):
        for case_id, ad_id, best, worst, additional, report_id in (
            ("case_642", "ad_191", 0, 2, 2, "secondary-report_2494"),
            ("case_643", "ad_107", 1, 3, 1, "secondary-report_2497"),
        ):
            with self.subTest(case_id=case_id):
                tools = self.dataset.case(case_id)
                result = run_case(tools)
                allocation, = result.row["allocations_json"]
                self.assertEqual(allocation["ad_variant_id"], ad_id)
                self.assertEqual(allocation["allocation_usd"], 140)
                self.assertEqual(result.row["unallocated_budget_usd"], "0.00")
                metric = next(m for m in result.row["decision_metrics_json"] if m["ad_variant_id"] == "ad_191")
                self.assertEqual(metric["secondary"]["status"], "pending")
                self.assertIsNone(metric["secondary"]["value"])
                audit = metric["secondary_audit"]
                self.assertEqual((audit["best_rate_pct"], audit["worst_rate_pct"], audit["max_additional_misroutes"]),
                                 (best, worst, additional))
                self.assertEqual(audit["report_id"], report_id)
                self.assertEqual(audit["passes_worst_case"], ad_id == "ad_191")
                cited = {entry["source_id"] for entry in result.row["evidence_refs_json"]}
                self.assertTrue({case_id, audit["delivery_id"], report_id} <= cited)
                self.assertIn(f"worst-case rate is {worst}%", result.row["rationale"])
                self.assertEqual(evaluate_case(tools, result.row, result.trace).status, "PASS")

    def test_rejects_an_outdated_or_inconsistent_handoff(self):
        tools = self.dataset.case("case_642")
        for request in (
            replace(tools.request, question=tools.request.question.replace("98 adjudicated", "97 adjudicated")),
            replace(tools.request, as_of=tools.request.as_of.replace(day=22)),
        ):
            with self.subTest(request=request):
                candidate = next(c for c in build_plan(CaseTools(self.dataset, request, False)).candidates
                                 if c.ad_id == "ad_191")
                self.assertIsNone(candidate.secondary_audit)
                self.assertIsNot(candidate.meets_secondary_limit, True)

    def test_verifier_rejects_the_failing_bound_and_evaluator_rejects_tampering(self):
        tools = self.dataset.case("case_643")
        plan = build_plan(tools)
        spanish = next(c for c in plan.candidates if c.ad_id == "ad_191")
        forced = replace(plan, allocations=(Allocation(*spanish.key, Decimal(140)),))
        self.assertIn("secondary_limit_failed", {v.code for v in verify_plan(tools, forced)})

        result = run_case(tools)
        row = deepcopy(result.row)
        metric = next(m for m in row["decision_metrics_json"] if m["ad_variant_id"] == "ad_191")
        metric["secondary_audit"]["worst_rate_pct"] = 2
        codes = {v.code for v in evaluate_case(tools, row, result.trace).findings}
        self.assertIn("secondary_audit_bounds", codes)
