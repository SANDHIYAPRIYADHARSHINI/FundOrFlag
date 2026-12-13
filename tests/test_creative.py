"""Verify source media, creative clearances, and opening-edit recipes."""

import importlib.util
import os
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import av

from fundorflag.agent import run_case
from fundorflag.evaluation import evaluate_case
from fundorflag.features.creative_evidence import inspect_original
from fundorflag.features.creative_render import render_opening_test
from fundorflag.tools import Dataset
from fundorflag.tools.evidence import CreativeAsset


class ObservationBindingTests(unittest.TestCase):
    def test_reviewed_image_observation_does_not_transfer_to_replaced_bytes(self):
        relative_path = "media/apple/android-trade-in-1059952120380116.jpg"
        with TemporaryDirectory() as folder:
            file = Path(folder) / "changed.jpg"
            file.write_bytes(b"Different image bytes")
            asset = inspect_original(CreativeAsset(relative_path, "image/jpeg", file))
            self.assertEqual(asset.observations, ())


@unittest.skipUnless(os.getenv("FUNDORFLAG_DATASET"), "Set FUNDORFLAG_DATASET to check original creatives")
class OfficialCreativesTests(unittest.TestCase):
    def setUp(self):
        self.dataset = self.enterContext(Dataset(os.environ["FUNDORFLAG_DATASET"]))

    def test_both_starbucks_opening_tests_use_the_correct_source_window(self):
        for case_id, source_start, source_end, opening_rate, lift_rate in (
            ("case_01", 3000, 4000, 1.19, 5.22),
            ("case_34", 4000, 7800, 0.71, 5.28),
        ):
            with self.subTest(case_id=case_id):
                tools = self.dataset.case(case_id, sample=True)
                result = run_case(tools)
                proposal = result.row["creative_recommendations_json"][0]
                self.assertEqual(proposal["kind"], "opening_test")
                clip = proposal["source_clip"]
                self.assertEqual((clip["start_ms"], clip["end_ms"]), (source_start, source_end))
                self.assertEqual(proposal["original_duration_ms"], 10000)
                self.assertEqual(proposal["timeline"][0]["cta_per_100_starts"], opening_rate)
                segment = next(row for row in proposal["timeline"] if row["start_ms"] == source_start)
                self.assertEqual(segment["cta_per_100_starts"], lift_rate)
                self.assertFalse(proposal["timeline"][-1]["within_original"])
                self.assertTrue(all(part["end_ms"] <= 10000 for part in proposal["storyboard"]))
                self.assertNotEqual(evaluate_case(tools, result.row, result.trace).status, "FAIL")

    def test_video_window_and_image_cues_constrain_rollout(self):
        for id_, sound_choice, blocked in (
            ("case_71", "ad_200", "ad_201"),
            ("case_127", "ad_196", "ad_197"),
            ("case_236", "ad_13", "ad_12"),
            ("case_241", "ad_211", "ad_210"),
            ("case_249", "ad_192", "ad_193"),
        ):
            with self.subTest(case=id_):
                tools = self.dataset.case(id_)
                result = run_case(tools)
                self.assertEqual([line["ad_variant_id"] for line in result.row["allocations_json"]], [sound_choice])
                found = {item["ad_id"]: item for item in result.trace["creative_clearances"]}
                self.assertTrue(found[sound_choice]["approved"])
                self.assertFalse(found[blocked]["approved"])
                self.assertNotEqual(evaluate_case(tools, result.row, result.trace).status, "FAIL")

    def test_evaluator_rejects_forged_clip_bounds_and_engagement(self):
        tools = self.dataset.case("case_34", sample=True)
        result = run_case(tools)
        row = deepcopy(result.row)
        proposal = row["creative_recommendations_json"][0]
        proposal["source_clip"]["end_ms"] = 10100
        verdict = evaluate_case(tools, row, result.trace)
        self.assertIn("creative_clip_bounds", {finding.code for finding in verdict.findings})

        row = deepcopy(result.row)
        row["creative_recommendations_json"][0]["timeline"][0]["cta_clicks"] = 800
        verdict = evaluate_case(tools, row, result.trace)
        self.assertIn("creative_timeline_mismatch", {finding.code for finding in verdict.findings})

    def test_copy_and_peer_reference_use_the_catalog(self):
        copy = run_case(self.dataset.case("case_30", sample=True)).row["creative_recommendations_json"]
        self.assertIn("Run the starter tests", copy[0]["proposed_headline"])
        result = run_case(self.dataset.case("case_33", sample=True, include_peers=True))
        peer = next(item for item in result.row["creative_recommendations_json"] if item["kind"] == "peer_reference")
        self.assertEqual(peer["ad_variant_id"], "ad_91")
        self.assertIn("35% off", peer["reference"])
        self.assertNotIn("ad_91", {line["ad_variant_id"] for line in result.row["allocations_json"]})

    @unittest.skipUnless(importlib.util.find_spec("imageio_ffmpeg"), "Install render extra to test exported video")
    def test_renders_clip_with_original_runtime_and_audio(self):
        result = run_case(self.dataset.case("case_34", sample=True))
        recipe = result.row["creative_recommendations_json"][0]
        with TemporaryDirectory() as folder:
            output = Path(folder) / "opening-test.mp4"
            render_opening_test(self.dataset.root, recipe, output)
            with av.open(output) as rendered:
                stream = rendered.streams.video[0]
                duration_ms = int(stream.duration * stream.time_base * 1000)
                self.assertAlmostEqual(duration_ms, recipe["original_duration_ms"], delta=34)
                self.assertEqual(len(rendered.streams.audio), 1)


if __name__ == "__main__":
    unittest.main()
