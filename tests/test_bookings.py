"""Regression checks for requests with signed, indivisible rollout prices."""

import os
import unittest
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal

from fundorflag.agent import run_case
from fundorflag.engine import build_plan
from fundorflag.engine.bookings import booking_options, choose_booking
from fundorflag.engine.models import Allocation
from fundorflag.evaluation import evaluate_case
from fundorflag.tools import Dataset
from fundorflag.verifier import verify_or_repair


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class BookingDatasetTests(unittest.TestCase):
    def setUp(self):
        self.dataset = self.enterContext(Dataset(os.environ["FUNDORFLAG_DATASET"]))

    def test_all_signed_booking_cases_match_the_source_calculations(self):
        for case_id, ad_id, scope_id, price, forecast, balance in (
            ("case_54", "ad_41", "scope_336", 150, 11, 10),
            ("case_63", "ad_28", "scope_345", 131, 15, 14),
            ("case_197", "ad_76", "scope_417", 142, 32, 13),
            ("case_247", "ad_132", "scope_451", 107, 17, 13),
            ("case_307", "ad_42", "scope_480", 151, 18, 9),
            ("case_308", "ad_131", "scope_482", 112, 12, 8),
            ("case_440", "ad_29", "scope_556", 138, 19, 7),
            ("case_477", "ad_12", "scope_568", 116, 18, 14),
            ("case_520", "ad_13", "scope_596", 123, 13, 7),
            ("case_586", "ad_75", "scope_638", 139, 29, 16),
        ):
            with self.subTest(case_id=case_id):
                tools = self.dataset.case(case_id)
                result = run_case(tools)
                allocation, = result.row["allocations_json"]
                self.assertEqual((allocation["ad_variant_id"], allocation["scope"]["scope_id"]), (ad_id, scope_id))
                self.assertEqual(allocation["allocation_usd"], price)
                self.assertEqual(Decimal(result.row["unallocated_budget_usd"]), balance)
                winner = next(item for item in result.trace["whole_bookings"] if item["ad_id"] == ad_id)
                self.assertEqual(winner["projected_qualifying_outcomes"], forecast)
                cited = {item["source_id"] for item in result.row["evidence_refs_json"]}
                self.assertTrue({winner["delivery_id"], winner["quote_id"]} <= cited)
                verdict = evaluate_case(tools, result.row, result.trace)
                self.assertEqual(verdict.status, "PASS", verdict.findings)

    def test_weaker_whole_booking_is_repaired(self):
        tools = self.dataset.case("case_54")
        plan = build_plan(tools)
        options = booking_options(tools, plan.candidates)
        winner = choose_booking(options)
        alternative = next(option for option in options if option.key != winner.key)
        self.assertEqual(alternative.projected_outcomes, 7)
        weaker = replace(
            plan,
            allocations=(Allocation(*alternative.key, alternative.price_usd),),
            unallocated_budget_usd=tools.request.budget_usd - alternative.price_usd,
        )
        verified = verify_or_repair(tools, weaker)
        self.assertEqual(verified.plan, plan)
        self.assertIn("weaker_whole_booking", {item.code for item in verified.initial_violations})

    def test_evaluator_rejects_an_inflated_booking_forecast(self):
        tools = self.dataset.case("case_54")
        result = run_case(tools)
        row = deepcopy(result.row)
        row["decision_metrics_json"][0]["booking_forecast"]["projected_qualifying_outcomes"] += 1
        verdict = evaluate_case(tools, row, result.trace)
        self.assertIn("booking_forecast", {item.code for item in verdict.findings})
