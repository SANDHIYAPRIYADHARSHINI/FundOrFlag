"""Check campaign calculations, constraints, and deterministic repair."""

import csv
import json
import os
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from fundorflag.engine import Allocation, build_plan
from fundorflag.tools import Dataset
from fundorflag.tools.evidence import ScopeEvidence
from fundorflag.tools.requests import Request
from fundorflag.verifier import InvalidPlan, verify_or_repair, verify_plan


class EvidenceFixture:
    """Source-shaped rows for two approved variants and one ineligible scope."""

    request = Request(
        case_id="case_test",
        campaign_id="campaign_test",
        question="Book the eligible placement.",
        as_of=date(2026, 1, 10),
        decision_deadline=date(2026, 1, 12),
        budget_usd=Decimal("125"),
        objective="cost_per_outcome",
        success_event="order",
        outcome_value_usd=None,
        incentive_cost_usd=None,
        secondary_metric="return_rate",
        secondary_operator="<=",
        secondary_limit_pct=Decimal("8"),
    )

    def __init__(self):
        self.delivery_rows = tuple(
            {
                "ad_id": ad,
                "scope_id": scope,
                "delivery_id": delivery,
                "ad_source": "campaign",
                "delivery_date": "2026-01-01",
                "spend_usd": spend,
            }
            for delivery, ad, scope, spend in (
                ("d1", "ad_1", "scope_A", 20),
                ("d2", "ad_1", "scope_A", 30),
                ("d3", "ad_2", "scope_A", 60),
                ("d4", "ad_3", "archive", 40),
            )
        )
        self.outcome_rows = tuple(
            {
                "report_id": f"{delivery}-{event}",
                "delivery_id": delivery,
                "event": event,
                "stage": "outcome" if event == "order" else "funnel",
                "count": count,
                "measurement_definition": "fulfilled order" if event == "order" else None,
                "reported_on": "2026-01-09",
                "settles_on": None,
            }
            for delivery, event, count in (
                ("d1", "order", 8),
                ("d2", "order", 12),
                ("d3", "order", 10),
                ("d4", "order", 100),
                ("d3", "click", 300),
            )
        )
        self.secondary_rows = tuple(
            {
                "report_id": f"{delivery}-returns",
                "delivery_id": delivery,
                "metric": "return_rate",
                "numerator": numerator,
                "denominator": denominator,
                "window_days": 3,
                "reported_on": "2026-01-09",
                "settles_on": None,
            }
            for delivery, numerator, denominator in (
                ("d1", 0, 10),
                ("d2", 2, 30),
                ("d3", 1, 25),
                ("d4", 0, 10),
            )
        )
        self.cap_rows = ({
            "ad_id": "ad_1", "scope_id": "scope_A", "limit_id": "ad_limit",
            "max_spend_usd": 40, "remaining_capacity": 10,
            "reported_on": "2026-01-05", "effective_on": "2026-01-05",
        },)

    def scope(self):
        scopes = (
            {"scope_id": "scope_A", "eligible": 1, "max_spend_usd": 100},
            {"scope_id": "archive", "eligible": 0, "max_spend_usd": 125},
        )
        return ScopeEvidence(scopes, (), self.cap_rows)

    def deliveries(self):
        return self.delivery_rows

    def outcomes(self):
        return self.outcome_rows

    def secondary(self):
        return self.secondary_rows

    def ab_tests(self):
        return ()

    def video_segments(self):
        return ()


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tools = EvidenceFixture()

    def test_uses_qualifying_outcomes_and_joint_spend_caps(self):
        plan = verify_or_repair(self.tools).plan
        self.assertEqual(
            plan.allocations,
            (Allocation("ad_1", "scope_A", Decimal(25)), Allocation("ad_2", "scope_A", Decimal(75))),
        )
        self.assertEqual(plan.unallocated_budget_usd, Decimal(25))
        candidate = next(c for c in plan.candidates if c.ad_id == "ad_1")
        self.assertEqual(candidate.qualifying_outcomes, 20)
        self.assertEqual(candidate.primary.value, Decimal("2.50"))
        self.assertEqual(candidate.secondary.value, Decimal(5))
        self.assertEqual(candidate.spend_ceiling_usd, Decimal(25))
        self.assertNotIn("d3-click", plan.evidence_ids)

    def test_secondary_partial_windows_and_exact_floor(self):
        self.tools.request = replace(self.tools.request, secondary_operator=">=", secondary_limit_pct=Decimal(5))
        plan = build_plan(self.tools)
        self.assertEqual([allocation.ad_id for allocation in plan.allocations], ["ad_1"])
        rows = self.tools.secondary_rows
        self.tools.secondary_rows = (
            rows[0],
            dict(rows[1], numerator=None, settles_on="2026-01-11"),
            *rows[2:],
        )
        plan = verify_or_repair(self.tools).plan
        candidate = next(c for c in plan.candidates if c.ad_id == "ad_1")
        self.assertEqual(candidate.secondary.status, "partial_window")
        self.assertIsNone(candidate.meets_secondary_limit)
        self.assertEqual(candidate.expected_settlement_dates, (date(2026, 1, 11),))
        self.assertEqual(plan.unallocated_budget_usd, Decimal(125))

    def test_net_value_includes_incentives_and_requires_positive_conservative_return(self):
        self.tools.request = replace(
            self.tools.request, objective="net_value",
            outcome_value_usd=Decimal(10), incentive_cost_usd=Decimal(3),
        )
        plan = build_plan(self.tools)
        candidate = next(c for c in plan.candidates if c.ad_id == "ad_1")
        self.assertEqual(candidate.primary.value, Decimal(90))
        self.assertGreater(candidate.score, 0)
        self.tools.request = replace(self.tools.request, incentive_cost_usd=Decimal(9))
        plan = verify_or_repair(self.tools).plan
        self.assertEqual(plan.allocations, ())
        self.assertEqual(plan.unallocated_budget_usd, Decimal(125))

    def test_verifier_rejects_invalid_sources_eligibility_and_budgets(self):
        good = build_plan(self.tools)
        bad = replace(
            good,
            case_id="another_case",
            allocations=(
                Allocation("ad_1", "scope_A", Decimal(45)),
                Allocation("ad_2", "scope_A", Decimal(75)),
                Allocation("ad_2", "scope_A", Decimal(1)),
                Allocation("ad_3", "archive", Decimal(10)),
                Allocation("ad_8", "scope_A", Decimal(1)),
            ),
            evidence_ids=good.evidence_ids[1:] + ("later-report",),
        )
        violations = {violation.code for violation in verify_plan(self.tools, bad)}
        self.assertEqual(violations, {
            "case_id", "ad_spend_cap", "remaining_capacity", "duplicate_placement", "scope_spend_cap",
            "ineligible_scope", "unknown_placement", "budget_balance", "invalid_evidence_ref",
            "missing_evidence_ref",
        })
        repaired = verify_or_repair(self.tools, bad)
        self.assertTrue(repaired.repaired)
        self.assertEqual(repaired.plan, good)
        with patch("fundorflag.verifier.checks.build_plan", return_value=bad) as rebuild:
            with self.assertRaises(InvalidPlan):
                verify_or_repair(self.tools, bad)
            rebuild.assert_called_once_with(self.tools)


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class EngineSampleTests(unittest.TestCase):
    def test_all_worked_cases_reconcile_and_verify(self):
        with Dataset(os.environ["FUNDORFLAG_DATASET"]) as data:
            with (data.root / "sample_output.csv").open(encoding="utf-8-sig", newline="") as source:
                worked_plans = {row["case_id"]: row for row in csv.DictReader(source)}
            differing_cases = set()
            for request in data.requests(sample=True):
                with self.subTest(case_id=request.case_id):
                    tools = data.case(request.case_id, sample=True, include_peers=True)
                    checked = verify_or_repair(tools)
                    self.assertFalse(checked.repaired)
                    plan = checked.plan
                    worked = worked_plans[request.case_id]
                    expected = {
                        (a["ad_variant_id"], a["scope"]["scope_id"]): Decimal(str(a["allocation_usd"]))
                        for a in json.loads(worked["allocations_json"])
                    }
                    actual = {allocation.key: allocation.amount_usd for allocation in plan.allocations}
                    if actual != expected:
                        differing_cases.add(request.case_id)
                    self.assertEqual(plan.unallocated_budget_usd, Decimal(worked["unallocated_budget_usd"]))

                    candidates = {candidate.key: candidate for candidate in plan.candidates}
                    for row in json.loads(worked["decision_metrics_json"]):
                        key = row["ad_variant_id"], row["scope"]["scope_id"]
                        candidate = candidates[key]
                        for name, metric in (("primary", candidate.primary), ("secondary", candidate.secondary)):
                            expected_metric = row[name]
                            self.assertEqual(metric.status, expected_metric["status"])
                            expected_value = expected_metric["value"]
                            if expected_value is None:
                                self.assertIsNone(metric.value)
                            else:
                                self.assertLessEqual(
                                    abs(Decimal(metric.value) - Decimal(str(expected_value))), Decimal("0.01")
                                )
                        self.assertEqual(candidate.meets_secondary_limit, row["secondary"]["meets_limit"])
            self.assertEqual(differing_cases, {"case_06", "case_22"})


if __name__ == "__main__":
    unittest.main()
