"""Exercise the shared request cap in planning, verification, and output."""

import os
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal

from fundorflag.agent import run_case
from fundorflag.engine import Allocation, build_plan
from fundorflag.engine.limits import request_shared_ad_cap
from fundorflag.evaluation import evaluate_case
from fundorflag.tools import Dataset
from fundorflag.verifier import verify_or_repair, verify_plan
from test_engine import EvidenceFixture

_REQUEST_CAP = (
    "The shared cap covers ad_1 and ad_2 together. "
    "The shared cap published and effective on 2026-01-11 is $150. "
    "The shared cap published and effective on 2026-01-02 was $130. "
    "The shared cap published and effective on 2026-01-10 is $70."
)


class SharedCapTests(unittest.TestCase):
    def setUp(self):
        self.tools = EvidenceFixture()
        self.tools.request = replace(self.tools.request, question=_REQUEST_CAP)

    def test_selects_latest_effective_revision_including_cutoff_day(self):
        request = self.tools.request
        cap = request_shared_ad_cap(request)
        self.assertEqual(cap.ad_ids, ("ad_1", "ad_2"))
        self.assertEqual(cap.effective_on, date(2026, 1, 10))
        self.assertEqual(cap.amount_usd, Decimal(70))
        previous = request_shared_ad_cap(replace(request, as_of=date(2026, 1, 9)))
        self.assertEqual(previous.amount_usd, Decimal(130))
        upcoming = request_shared_ad_cap(replace(request, as_of=date(2026, 1, 1)))
        self.assertIsNone(upcoming.amount_usd)

    def test_shared_budget_accumulates_across_scopes_alongside_existing_caps(self):
        scope = self.tools.scope()
        second_scope = {"scope_id": "scope_B", "eligible": 1, "max_spend_usd": 90}
        self.tools.scope = lambda: replace(scope, client_scopes=scope.client_scopes + (second_scope,))
        self.tools.delivery_rows = tuple(
            dict(row, scope_id="scope_B") if row["ad_id"] == "ad_2" else row
            for row in self.tools.delivery_rows
        )
        checked = verify_or_repair(self.tools)
        self.assertFalse(checked.repaired)
        self.assertEqual(checked.plan.allocations, (
            Allocation("ad_1", "scope_A", Decimal(25)),
            Allocation("ad_2", "scope_B", Decimal(45)),
        ))
        self.assertEqual(checked.plan.unallocated_budget_usd, Decimal(55))

        first, second = checked.plan.allocations
        overstated = replace(
            checked.plan,
            allocations=(first, replace(second, amount_usd=Decimal(46))),
            unallocated_budget_usd=Decimal(54),
        )
        self.assertEqual([issue.code for issue in verify_plan(self.tools, overstated)], ["request_shared_cap"])
        self.assertEqual(verify_or_repair(self.tools, overstated).plan, checked.plan)

    def test_unresolved_shared_caps_hold_only_the_listed_variants(self):
        self.tools.request = replace(
            self.tools.request, question="The shared cap covers ad_1 and ad_8 together."
        )
        plan = build_plan(self.tools)
        self.assertEqual(plan.allocations, (Allocation("ad_2", "scope_A", Decimal(100)),))
        self.assertEqual(plan.unallocated_budget_usd, Decimal(25))
        self.assertFalse(verify_plan(self.tools, plan))

    def test_explicit_zero_cap_is_enforced(self):
        self.tools.request = replace(self.tools.request, question=_REQUEST_CAP.replace("$70", "$0"))
        plan = verify_or_repair(self.tools).plan
        self.assertEqual(plan.allocations, ())
        self.assertEqual(plan.unallocated_budget_usd, self.tools.request.budget_usd)


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class ScoredSharedCapTests(unittest.TestCase):
    def test_scored_cases_reconcile_and_export_the_applied_cap(self):
        cases = 0
        with Dataset(os.environ["FUNDORFLAG_DATASET"]) as dataset:
            for request in dataset.requests():
                cap = request_shared_ad_cap(request)
                if cap is None:
                    continue
                cases += 1
                with self.subTest(case_id=request.case_id):
                    tools = dataset.case(request.case_id)
                    output = run_case(tools)
                    allocations = output.row["allocations_json"]
                    spent = sum(
                        Decimal(str(item["allocation_usd"]))
                        for item in allocations if item["ad_variant_id"] in cap.ad_ids
                    )
                    self.assertEqual(spent, cap.amount_usd)
                    self.assertEqual(
                        spent + Decimal(output.row["unallocated_budget_usd"]), request.budget_usd,
                    )
                    self.assertEqual(output.trace["request_shared_ad_cap"]["source_id"], request.case_id)
                    self.assertEqual(output.trace["request_shared_ad_cap"]["effective_on"], cap.effective_on.isoformat())
                    request_note = next(
                        item["detail"] for item in output.row["evidence_refs_json"]
                        if item["source_id"] == request.case_id
                    )
                    self.assertIn(f"{cap.amount_usd:.2f}", request_note)
                    self.assertNotEqual(evaluate_case(tools, output.row, output.trace).status, "FAIL")
        self.assertEqual(cases, 18)


if __name__ == "__main__":
    unittest.main()
