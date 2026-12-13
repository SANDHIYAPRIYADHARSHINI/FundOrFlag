"""Exercise the public case tools against controlled SQLite fixtures."""

import csv
import json
import os
import sqlite3
import tempfile
import unittest
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from fundorflag.tools import Dataset


class CaseToolsTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self._write_inputs()
        self.data = self.enterContext(Dataset(self.root))
        self.case = self.data.case("case_a")

    def _write_db(self, table, sql):
        with closing(sqlite3.connect(self.root / f"{table}.sqlite")) as db, db:
            db.executescript(sql)

    def _write_inputs(self):
        with (self.root / "marketing_requests.csv").open("w", newline="", encoding="utf-8") as f:
            fields = {
                "case_id": "case_a",
                "campaign_id": "campaign_a",
                "question": "Where should we spend?",
                "as_of": "2026-01-10",
                "decision_deadline": "2026-01-13",
                "budget_usd": "350.50",
                "objective": "cost_per_outcome",
                "success_event": "order",
                "outcome_value_usd": "",
                "incentive_cost_usd": "0",
                "secondary_metric": "return_rate",
                "secondary_operator": "<=",
                "secondary_limit_pct": "10",
            }
            writer = csv.DictWriter(f, fieldnames=fields.keys())
            writer.writeheader()
            writer.writerow(fields)
        briefs = self.root / "campaign_briefs"
        briefs.mkdir()
        (briefs / "brand-a.md").write_text(
            "# Brand A\n\n- **Campaign ID** " + chr(96) + "campaign_a" + chr(96) + "\n",
            encoding="utf-8",
        )
        media = self.root / "media"
        media.mkdir()
        for filename in ("first.jpg", "second.jpg", "video.mp4"):
            (media / filename).write_bytes(b"fixture")
        self._write_db("ads", """
            CREATE TABLE ads (ad_id TEXT, campaign_id TEXT, ad_source TEXT, media_path TEXT);
            INSERT INTO ads VALUES
                ('ad_a', 'campaign_a', 'campaign', 'media/first.jpg' || char(10) || 'media/second.jpg'),
                ('ad_video', 'campaign_a', 'campaign', 'media/video.mp4'),
                ('ad_missing', 'campaign_a', 'campaign', 'media/missing.jpg'),
                ('ad_bad_path', 'campaign_a', 'campaign', 'media/../outside.jpg'),
                ('ad_other', 'campaign_b', 'campaign', ''),
                ('peer_a', 'campaign_a', 'peer', ''),
                ('peer_b', 'campaign_b', 'peer', '');
            """)
        self._write_db("case_scopes", """
            CREATE TABLE case_scopes (scope_id TEXT, case_id TEXT, eligible INTEGER);
            INSERT INTO case_scopes VALUES
                ('scope_a', 'case_a', 1), ('scope_reject', 'case_a', 0),
                ('scope_other', 'case_b', 1), ('scope_peer', NULL, NULL);
            """)
        self._write_db("delivery_report", """
            CREATE TABLE delivery_report (delivery_id TEXT, scope_id TEXT, ad_id TEXT, delivery_date TEXT);
            INSERT INTO delivery_report VALUES
                ('d1', 'scope_a', 'ad_a', '2026-01-09'),
                ('d2', 'scope_reject', 'ad_video', '2026-01-10'),
                ('future', 'scope_a', 'ad_a', '2026-01-11'),
                ('wrong_case', 'scope_other', 'ad_a', '2026-01-08'),
                ('wrong_campaign', 'scope_a', 'ad_other', '2026-01-08'),
                ('matched_peer', 'scope_peer', 'peer_a', '2026-01-08'),
                ('wrong_peer', 'scope_peer', 'peer_b', '2026-01-08');
            """)
        self._write_db("ad_limits", """
            CREATE TABLE ad_limits (
                limit_id TEXT, scope_id TEXT, ad_id TEXT, effective_on TEXT, reported_on TEXT,
                max_spend_usd REAL
            );
            INSERT INTO ad_limits VALUES
                ('old', 'scope_a', 'ad_a', '2026-01-04', '2026-01-04', 25),
                ('current', 'scope_a', 'ad_a', '2026-01-10', '2026-01-10', 55),
                ('future_effective', 'scope_a', 'ad_a', '2026-01-11', '2026-01-09', 300),
                ('future_report', 'scope_a', 'ad_a', '2026-01-10', '2026-01-11', 350),
                ('other_case', 'scope_other', 'ad_a', '2026-01-10', '2026-01-10', 100),
                ('other_campaign', 'scope_a', 'ad_other', '2026-01-10', '2026-01-10', 100);
            """)
        self._write_db("outcome_reports", """
            CREATE TABLE outcome_reports (
                report_id TEXT, delivery_id TEXT, event TEXT, reported_on TEXT, count INTEGER
            );
            INSERT INTO outcome_reports VALUES
                ('pending', 'd1', 'order', '2026-01-09', NULL),
                ('confirmed_zero', 'd1', 'order', '2026-01-10', 0),
                ('not_known', 'd1', 'order', '2026-01-11', 100),
                ('still_pending', 'd1', 'refund', '2026-01-10', NULL),
                ('wrong_case', 'wrong_case', 'order', '2026-01-10', 100),
                ('future_delivery', 'future', 'order', '2026-01-10', 100),
                ('benchmark', 'matched_peer', 'order', '2026-01-10', 40);
            """)
        self._write_db("secondary_reports", """
            CREATE TABLE secondary_reports (
                report_id TEXT, delivery_id TEXT, metric TEXT, reported_on TEXT, numerator INTEGER
            );
            INSERT INTO secondary_reports VALUES
                ('old', 'd1', 'return_rate', '2026-01-08', NULL),
                ('current', 'd1', 'return_rate', '2026-01-10', 0),
                ('future', 'd1', 'return_rate', '2026-01-11', 3);
            """)
        self._write_db("ab_tests", """
            CREATE TABLE ab_tests (
                comparison_id TEXT, arm_id TEXT, delivery_id TEXT, reported_on TEXT
            );
            INSERT INTO ab_tests VALUES
                ('complete', 'A', 'd1', '2026-01-09'),
                ('complete', 'B', 'd2', '2026-01-10'),
                ('pending', 'A', 'd1', '2026-01-09'),
                ('pending', 'B', 'd2', '2026-01-11'),
                ('outside', 'A', 'd1', '2026-01-10'),
                ('outside', 'B', 'wrong_case', '2026-01-10');
            """)
        self._write_db("video_segment_metrics", """
            CREATE TABLE video_segment_metrics (
                segment_report_id TEXT, delivery_id TEXT, segment_start_ms INTEGER,
                segment_end_ms INTEGER, reported_on TEXT
            );
            INSERT INTO video_segment_metrics VALUES
                ('seen', 'd2', 2500, 4500, '2026-01-10'),
                ('future', 'd2', 4500, 9000, '2026-01-11');
            """)

    def test_request_and_brief(self):
        self.assertEqual(self.case.request.budget_usd, Decimal("350.50"))
        self.assertIsNone(self.case.request.outcome_value_usd)
        self.assertEqual(self.case.request.incentive_cost_usd, Decimal(0))
        self.assertEqual(self.case.brief().source_path, "campaign_briefs/brand-a.md")
        with self.assertRaises(KeyError):
            self.data.case("unknown")

    def test_case_and_campaign_isolation_with_explicit_peer_opt_in(self):
        self.assertEqual([row["delivery_id"] for row in self.case.deliveries()], ["d1", "d2"])
        self.assertEqual(self.case.scope().peer_scopes, ())
        self.assertEqual([row["eligible"] for row in self.case.scope().client_scopes], [1, 0])
        peers = self.data.case("case_a", include_peers=True)
        self.assertEqual([row["scope_id"] for row in peers.scope().peer_scopes], ["scope_peer"])
        self.assertEqual([row["delivery_id"] for row in peers.deliveries()], ["d1", "d2", "matched_peer"])
        self.assertIn("benchmark", {row["report_id"] for row in peers.outcomes()})
        self.assertEqual(peers.creative_inspect("peer_a").ad["ad_source"], "peer")
        for case, ad_id in ((self.case, "peer_a"), (peers, "peer_b"), (self.case, "ad_other")):
            with self.subTest(ad_id=ad_id), self.assertRaises(KeyError):
                case.creative_inspect(ad_id)

    def test_cutoff_and_latest_snapshots_preserve_zero_and_null(self):
        outcomes = {row["report_id"]: row["count"] for row in self.case.outcomes()}
        self.assertEqual(outcomes, {"confirmed_zero": 0, "still_pending": None})
        secondary = {row["report_id"]: row["numerator"] for row in self.case.secondary()}
        self.assertEqual(secondary, {"current": 0})
        limits = self.case.scope().active_ad_limits
        self.assertEqual([(row["limit_id"], row["max_spend_usd"]) for row in limits], [("current", 55)])
        self.assertIs(self.case.outcomes(), self.case.outcomes())

    def test_comparisons_require_two_visible_arms(self):
        self.assertEqual(
            [(row["comparison_id"], row["arm_id"]) for row in self.case.ab_tests()],
            [("complete", "A"), ("complete", "B")],
        )

    def test_creative_paths_carousels_and_cutoff_segments(self):
        assets = self.case.creative_inspect("ad_a").assets
        self.assertEqual([asset.source_path for asset in assets], ["media/first.jpg", "media/second.jpg"])
        self.assertTrue(all(asset.media_type == "image/jpeg" and asset.local_file for asset in assets))
        self.assertIsNone(self.case.creative_inspect("ad_missing").assets[0].local_file)
        with self.assertRaises(ValueError):
            self.case.creative_inspect("ad_bad_path")
        video = self.case.creative_inspect("ad_video")
        self.assertEqual(video.assets[0].media_type, "video/mp4")
        self.assertEqual(video.segments, self.case.video_segments())
        self.assertEqual(
            [(row["segment_start_ms"], row["segment_end_ms"]) for row in video.segments],
            [(2500, 4500)],
        )


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check the official release")
class OfficialDatasetTests(unittest.TestCase):
    def test_all_sample_cases_and_worked_references(self):
        with Dataset(os.environ["FUNDORFLAG_DATASET"]) as data:
            self.assertEqual(len(data.requests()), 500)
            samples = data.requests(sample=True)
            self.assertEqual(len(samples), 37)
            with (data.root / "sample_output.csv").open(encoding="utf-8-sig", newline="") as f:
                sample_output = {row["case_id"]: row for row in csv.DictReader(f)}
            self.assertEqual({request.case_id for request in samples}, sample_output.keys())
            for request in samples:
                with self.subTest(case_id=request.case_id):
                    tools = data.case(request.case_id, sample=True, include_peers=True)
                    self.assertEqual(tools.brief().campaign_id, request.campaign_id)
                    cutoff = request.as_of.isoformat()
                    scope = tools.scope()
                    self.assertTrue(scope.client_scopes)
                    self.assertTrue(all(row["case_id"] == request.case_id for row in scope.client_scopes))
                    self.assertTrue(all(row["case_id"] is None for row in scope.peer_scopes))
                    for row in scope.active_ad_limits:
                        self.assertLessEqual(max(row["reported_on"], row["effective_on"]), cutoff)
                    delivery_ids = set()
                    creatives = set()
                    for row in tools.deliveries():
                        delivery_ids.add(row["delivery_id"])
                        creatives.add(row["ad_id"])
                        self.assertLessEqual(row["delivery_date"], cutoff)
                    for rows in (tools.outcomes(), tools.secondary(), tools.ab_tests(), tools.video_segments()):
                        for row in rows:
                            self.assertIn(row["delivery_id"], delivery_ids)
                            self.assertLessEqual(row["reported_on"], cutoff)
                    for ad_id in creatives:
                        for asset in tools.creative_inspect(ad_id).assets:
                            self.assertIsNotNone(asset.local_file)

                    sources = {request.case_id, request.campaign_id, tools.brief().source_path}
                    sources.update(creatives)
                    sources.update(delivery_ids)
                    for records, key in (
                        (scope.client_scopes, "scope_id"),
                        (scope.peer_scopes, "scope_id"),
                        (scope.active_ad_limits, "limit_id"),
                        (tools.outcomes(), "report_id"),
                        (tools.secondary(), "report_id"),
                        (tools.ab_tests(), "comparison_id"),
                        (tools.video_segments(), "segment_report_id"),
                    ):
                        sources.update(row[key] for row in records)
                    worked_refs = json.loads(sample_output[request.case_id]["evidence_refs_json"])
                    self.assertLessEqual({ref["source_id"] for ref in worked_refs}, sources)

            boston = data.case("case_01", sample=True)
            comparisons = defaultdict(set)
            for row in boston.ab_tests():
                comparisons[row["comparison_id"]].add(row["arm_id"])
            self.assertEqual(comparisons["ab-test_01"], {"arm_01", "arm_02"})


if __name__ == "__main__":
    unittest.main()
