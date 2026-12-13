"""Regression checks for comparison design, arm reconstruction, and reference extracts."""

import os
import unittest
from copy import deepcopy

from fundorflag.agent import run_case
from fundorflag.evaluation import evaluate_case
from fundorflag.tools import Dataset


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class ComparisonReviewTests(unittest.TestCase):
    def setUp(self):
        self.dataset = self.enterContext(Dataset(os.environ["FUNDORFLAG_DATASET"]))

    def _comparison(self, case_id):
        tools = self.dataset.case(case_id, include_peers=True)
        result = run_case(tools)
        verdict = evaluate_case(tools, result.row, result.trace)
        self.assertEqual(verdict.status, "PASS", verdict.findings)
        return next(item for item in result.row["comparisons_json"] if item["status"] == "analyzed")

    def test_only_reconciled_deliveries_are_pooled(self):
        clean = self._comparison("case_412")
        arm = clean["arm_results"][1]
        self.assertTrue(arm["pooled"])
        pooled, = arm["cohorts"]
        self.assertEqual(pooled["delivery_ids"], ["delivery_536", "delivery_537"])
        self.assertEqual(pooled["qualifying_outcomes"], 192)
        self.assertEqual(clean["review"]["isolated_element"], "opening line")

        contaminated = self._comparison("case_219")
        arm = contaminated["arm_results"][1]
        self.assertFalse(arm["pooled"])
        self.assertEqual(len(arm["cohorts"]), 2)
        self.assertIsNone(contaminated["review"]["isolated_element"])
        self.assertIn("audience settings differ", contaminated["review"]["confounds"])

    def test_latest_returns_correction_uses_same_qualifying_event(self):
        checked = self._comparison("case_161")
        result, = checked["arm_results"][1]["cohorts"]
        self.assertEqual(result["qualifying_outcomes"], 113)
        self.assertEqual(result["secondary"]["numerator"], 57)
        self.assertEqual(result["secondary"]["denominator"], 545)
        self.assertFalse(result["secondary"]["meets_limit"])
        self.assertIn("leads on the observed primary metric and misses the secondary limit", checked["finding"])

    def test_language_matches_served_ad_and_audience_setting_independently(self):
        english_audience = self._comparison("case_388")
        first, second = english_audience["review"]["language"]
        self.assertEqual((first["copy_language"], first["audience_language"], first["matches_audience"]),
                         ("te", "en-IN", False))
        self.assertEqual((second["copy_language"], second["audience_language"], second["matches_audience"]),
                         ("en", "en-IN", True))
        reversed_assignment = self._comparison("case_455")
        self.assertEqual(reversed_assignment["review"]["language"][0]["ad_variant_id"], "ad_216")
        self.assertEqual(self._comparison("case_640")["review"]["isolated_element"], "copy language")
        two_changes = self._comparison("case_641")
        self.assertEqual(two_changes["varied"], ["copy language", "CTA"])
        self.assertIsNone(two_changes["review"]["isolated_element"])

    def test_pending_guardrail_can_withhold_credit_for_an_isolated_design(self):
        review = self._comparison("case_643")
        self.assertEqual(review["review"]["tested_element"], "copy language")
        self.assertIsNone(review["review"]["isolated_element"])
        candidate, = review["arm_results"][1]["cohorts"]
        self.assertEqual(candidate["qualifying_outcomes"], 28)
        self.assertEqual(candidate["secondary"]["status"], "pending")

    def test_reference_uses_the_supplied_delivery_and_rejects_proxy_metrics(self):
        for case_id, source in (("case_46", "delivery_1963"), ("case_68", "delivery_1977")):
            with self.subTest(case_id=case_id):
                tools = self.dataset.case(case_id, include_peers=True)
                result = run_case(tools)
                self.assertIn(f"{source} cannot set a numeric target", result.row["rationale"])
                ids = {entry["source_id"] for entry in result.row["evidence_refs_json"]}
                self.assertIn(source, ids)
                copied = deepcopy(result.row)
                copied["rationale"] = copied["rationale"].split(" Benchmark review.")[0]
                verdict = evaluate_case(tools, copied, result.trace)
                self.assertIn("missing_benchmark_assessment", {item.code for item in verdict.findings})
