"""Exercise proposed experiment constraints and the signed test-slot examples."""

import os
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal

from fundorflag.agent import run_case
from fundorflag.evaluation import evaluate_case
from fundorflag.features.experiment_terms import QuoteSlot
from fundorflag.features.experiments import assess_options
from fundorflag.tools import Dataset
from fundorflag.tools.requests import Request


class SlotSelectionTests(unittest.TestCase):
    def test_selects_largest_feasible_slot_and_rounds_full_days_up(self):
        request = Request(
            case_id="case_fixture", campaign_id="fixture", as_of=date(2026, 1, 10),
            decision_deadline=date(2026, 1, 11), budget_usd=Decimal(100), objective="cost_per_outcome",
            success_event="order", outcome_value_usd=None, incentive_cost_usd=None,
            secondary_metric="returns", secondary_operator="<=", secondary_limit_pct=Decimal(8),
            question="Compare the signed slots and give a settled result by January 14.",
        )
        start = date(2026, 1, 10)
        slots = (
            QuoteSlot("small", "quote", Decimal(24), start_on=start,
                      minimum_per_arm=10, available_per_arm=14, daily_per_arm=8, review_days=2),
            QuoteSlot("larger", "quote", Decimal(30), start_on=start,
                      minimum_per_arm=18, available_per_arm=20, daily_per_arm=10, review_days=2),
            QuoteSlot("too large", "quote", Decimal(20), start_on=start,
                      minimum_per_arm=22, available_per_arm=29, daily_per_arm=10, review_days=2),
        )
        options, selected = assess_options(slots, Decimal(35), request)
        self.assertEqual(selected, "larger")
        self.assertEqual([item["delivery_days"] for item in options], [2, 2, 3])
        self.assertEqual([item["fits_deadline"] for item in options], [True, True, False])
        self.assertEqual(options[1]["result_deadline"], "2026-01-14")


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class ExperimentDatasetTests(unittest.TestCase):
    def setUp(self):
        self.dataset = self.enterContext(Dataset(os.environ["FUNDORFLAG_DATASET"]))

    def _plan(self, case_id, sample=False):
        tools = self.dataset.case(case_id, sample=sample, include_peers=True)
        result = run_case(tools)
        verdict = evaluate_case(tools, result.row, result.trace)
        self.assertNotEqual(verdict.status, "FAIL", verdict.findings)
        return tools, result

    def test_signed_quote_dates_and_budget(self):
        for case_id, cost, balance, date_, fits_budget, fits_deadline in (
            ("case_50", 50, 51, "2026-01-31", True, True),
            ("case_88", 50, 17, "2026-01-31", False, True),
            ("case_138", 46, 46, "2026-12-13", True, True),
            ("case_426", 46, 46, "2026-12-14", True, False),
        ):
            with self.subTest(case_id=case_id):
                _, result = self._plan(case_id)
                test = result.trace["proposed_experiment"]
                self.assertEqual((test["estimated_cost_usd"], test["available_for_test_usd"]), (cost, balance))
                self.assertEqual((test["fits_budget"], test["fits_deadline"]), (fits_budget, fits_deadline))
                self.assertEqual(test["result_on"], date_)
                self.assertEqual(Decimal(result.row["unallocated_budget_usd"]), balance)

    def test_competing_postman_slots_check_enrollment_and_timing_separately(self):
        _, first = self._plan("case_433")
        _, second = self._plan("case_459")
        ready, held = (result.trace["proposed_experiment"] for result in (first, second))
        self.assertEqual(ready["selected_option"], "accelerated")
        self.assertEqual(ready["result_on"], "2026-02-25")
        self.assertIsNone(held["selected_option"])
        self.assertEqual(held["test_options"][0]["days_past_deadline"], 1)
        self.assertEqual(held["test_options"][1]["sample_shortfall_per_arm"], 3)
        self.assertEqual(held["feasibility"], "defer_sample")

    def test_settled_zero_allows_test_pending_cohort_defers_despite_archive(self):
        _, verified = self._plan("case_55")
        tools, pending = self._plan("case_83")
        self.assertEqual(verified.trace["experiment_gate"]["count"], 0)
        self.assertEqual(verified.trace["proposed_experiment"]["control"]["ad_variant_id"], "ad_46")
        self.assertEqual(pending.trace["experiment_gate"]["state"], "pending")
        self.assertIsNone(pending.trace["proposed_experiment"])
        tampered = deepcopy(pending.row)
        tampered["comparisons_json"].append(verified.trace["proposed_experiment"])
        with_fake_test = evaluate_case(tools, tampered, pending.trace)
        self.assertIn("experiment_gate", {finding.code for finding in with_fake_test.findings})

    def test_priced_copy_experiments_preserve_rollout_balance(self):
        for case_id, balance, surplus, shortfall, affordable_per_arm in (
            ("case_636", 60, 10, 0, 30), ("case_637", 30, 0, 20, 15),
        ):
            with self.subTest(case_id=case_id):
                _, result = self._plan(case_id, sample=True)
                test = result.trace["proposed_experiment"]
                self.assertEqual(test["estimated_cost_usd"], 50)
                self.assertEqual(test["budget_surplus_usd"], surplus)
                self.assertEqual(test["budget_shortfall_usd"], shortfall)
                self.assertEqual(test["affordable_media_per_arm_usd"], affordable_per_arm)
                self.assertNotIn("fits_deadline", test)
                self.assertEqual(Decimal(result.row["unallocated_budget_usd"]), balance)

    def test_indivisible_rollout_price_cannot_be_interpreted_as_a_test_quote(self):
        tools = self.dataset.case("case_54")
        result = run_case(tools)
        self.assertIsNone(result.trace["proposed_experiment"])
        row = deepcopy(result.row)
        first = row["allocations_json"][0] | {"allocation_usd": 1}
        row["allocations_json"] = [first]
        row["unallocated_budget_usd"] = f"{tools.request.budget_usd - 1:.2f}"
        trace = result.trace | {"allocation": [first], "unallocated_budget_usd": row["unallocated_budget_usd"]}
        verdict = evaluate_case(tools, row, trace)
        self.assertIn("indivisible_booking", {finding.code for finding in verdict.findings})

    def test_rejects_forged_roster_and_slot_selection(self):
        tools, result = self._plan("case_459")
        row = deepcopy(result.row)
        test = next(item for item in row["comparisons_json"] if item["status"] == "proposed")
        test["test_options"][1]["available_per_arm"] = 16
        test["selected_option"] = "accelerated"
        test["fits_deadline"] = True
        checked = evaluate_case(tools, row, result.trace)
        self.assertTrue({"test_quote_details", "test_slot_choice", "test_timing"} <= {
            item.code for item in checked.findings
        })


if __name__ == "__main__":
    unittest.main()
