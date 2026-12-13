"""Verify unallocated-budget explanations against the supplied case evidence."""

import os
import unittest
from copy import deepcopy

from fundorflag.agent import run_case
from fundorflag.evaluation import evaluate_case
from fundorflag.tools import Dataset


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class UnlockBudgetTests(unittest.TestCase):
    def setUp(self):
        self.dataset = self.enterContext(Dataset(os.environ["FUNDORFLAG_DATASET"]))

    def test_dated_reports_are_linked_to_the_right_placement_and_deadline(self):
        tools = self.dataset.case("case_83")
        result = run_case(tools)
        review = result.trace["budget_review"]
        self.assertEqual(review["unallocated_budget_usd"], "78.00")
        hold = next(h for h in review["holds"] if h["reason"] == "insufficient_primary_evidence" and h["expected_on"])
        self.assertEqual((hold["ad_id"], hold["scope_id"], hold["expected_on"]), ("ad_75", "scope_356", "2026-04-27"))
        self.assertIn("after the 2026-04-26 decision deadline", result.row["rationale"])
        cited = {entry["source_id"] for entry in result.row["evidence_refs_json"]}
        self.assertTrue(set(hold["source_ids"]) <= cited)
        self.assertTrue(any(item.startswith("outcome-report_") for item in hold["source_ids"]))

    def test_shared_cap_and_one_block_explain_actual_unused_budget(self):
        for case_id, reason, balance, wording in (
            ("case_82", "shared_cap_binding", "15.00", "USD 110.00 shared cap"),
            ("case_54", "one_block_limit", "10.00", "signed USD 150.00 block"),
            ("case_62", "capacity_binding", "63.00", "0 units of remaining capacity"),
        ):
            with self.subTest(case_id=case_id):
                result = run_case(self.dataset.case(case_id))
                review = result.trace["budget_review"]
                self.assertEqual(review["unallocated_budget_usd"], balance)
                self.assertTrue(any(hold["reason"] == reason for hold in review["holds"]))
                self.assertIn(wording, result.row["rationale"])

    def test_scope_total_and_failing_guardrail_have_distinct_actions(self):
        result = run_case(self.dataset.case("case_01", sample=True))
        holds = result.trace["budget_review"]["holds"]
        hold = next(h for h in holds if h["reason"] == "scope_cap_binding")
        self.assertIn("uses USD 110.00 of its USD 110.00 scope cap", hold["detail"])
        guardrail = next(h for h in holds if h["reason"] == "secondary_limit_failed")
        self.assertIn("3/25", guardrail["detail"])
        self.assertIn("<= 10.0%", guardrail["detail"])

    def test_evaluator_rejects_invented_settlement_and_missing_rationale(self):
        tools = self.dataset.case("case_83")
        result = run_case(tools)
        trace = deepcopy(result.trace)
        trace["budget_review"]["holds"][0]["expected_on"] = "2026-04-25"
        row = result.row | {"rationale": "Wait for an update."}
        checked = evaluate_case(tools, row, trace)
        self.assertTrue({"budget_review_trace", "budget_review_rationale"} <= {item.code for item in checked.findings})
