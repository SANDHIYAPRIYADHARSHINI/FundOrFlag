"""Validate creative claims against linked media and scoped source windows."""

from decimal import Decimal, ROUND_HALF_UP

from fundorflag.features.creative_evidence import contained_segments, inspect_original
from fundorflag.tools import CaseTools


def _in_bounds(clip: dict, source_path: str, duration_ms: int) -> bool:
    return clip["source_path"] == source_path and 0 <= clip["start_ms"] < clip["end_ms"] <= duration_ms


def _window_matches(item: dict, row, duration_ms: int) -> bool:
    rate = (
        (Decimal(row["cta_clicks"] * 100) / row["playbacks_at_start"]).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if row["playbacks_at_start"] and row["cta_clicks"] is not None else None
    )
    actual_rate = item["cta_per_100_starts"]
    return (
        item["start_ms"] == row["segment_start_ms"]
        and item["end_ms"] == row["segment_end_ms"]
        and item["playbacks_at_start"] == row["playbacks_at_start"]
        and item["playbacks_at_end"] == row["playbacks_at_end"]
        and item["cta_clicks"] == row["cta_clicks"]
        and item["within_original"] == (row["segment_end_ms"] <= duration_ms)
        and (actual_rate is None if rate is None else actual_rate is not None and Decimal(str(actual_rate)) == rate)
    )


def check_creative(tools: CaseTools, item: dict, cited: set[str]) -> list[tuple[str, str]]:
    """Check evidence for a creative recommendation without scoring its artistic quality."""
    ad_id = item["ad_variant_id"]
    clip = item.get("source_clip")
    image = item.get("source_image")
    if ad_id is None:
        return [] if not clip and not image else [("creative_asset", "A source asset needs a catalog variant.")]
    if ad_id not in cited:
        return [("uncited_creative", ad_id)]
    try:
        creative = tools.creative_inspect(ad_id)
    except KeyError:
        return [("creative_asset", f"{ad_id} is outside the campaign evidence.")]

    if not clip and not image:
        if item.get("reference") and item["reference"] != creative.ad["ad_copy"]:
            return [("creative_copy_mismatch", ad_id)]
        return []
    if clip and image:
        return [("creative_asset", "Use either a verified video clip or a still image for each recommendation.")]

    path = (clip or image)["source_path"]
    original = next((asset for asset in creative.assets if asset.source_path == path and asset.local_file), None)
    if original is None or path not in cited:
        return [("creative_asset", f"{path} is not a cited original for {ad_id}.")]
    source = inspect_original(original)
    if image:
        correct = any(note.frame_ms is None and note.detail == image["observed_detail"] for note in source.observations)
        return [] if correct else [("creative_image_mismatch", path)]

    duration = source.duration_ms
    if duration is None or item.get("original_duration_ms") != duration or not _in_bounds(clip, path, duration):
        return [("creative_clip_bounds", f"{path} clip exceeds the measured original video bounds.")]
    delivery_id = item.get("delivery_id")
    scoped = any(
        row["delivery_id"] == delivery_id and row["scope_id"] == item.get("scope_id") and row["ad_id"] == ad_id
        for row in tools.deliveries()
    )
    if not scoped or delivery_id not in cited:
        return [("creative_delivery", f"{ad_id} does not have the cited delivery in this scope.")]

    rows = contained_segments(creative, {delivery_id})
    windows = {row["segment_report_id"]: row for row in rows}
    timeline = item.get("timeline", [])
    if len(timeline) != len(windows) or {value["source_id"] for value in timeline} != windows.keys():
        return [("creative_timeline_coverage", delivery_id)]
    issues = [
        ("creative_timeline_mismatch", value["source_id"]) for value in timeline
        if value["source_id"] not in cited or not _window_matches(value, windows[value["source_id"]], duration)
    ]
    if not any(row["segment_start_ms"] <= clip["start_ms"] < clip["end_ms"] <= row["segment_end_ms"] for row in rows):
        issues.append(("creative_clip_coverage", f"{path} clip is outside the recorded served windows."))

    detail, frame_ms = clip.get("observed_detail"), clip.get("observed_frame_ms")
    if detail is not None or frame_ms is not None:
        if not any(
            note.frame_ms is not None and note.frame_ms == frame_ms and note.detail == detail
            and clip["start_ms"] <= note.frame_ms < clip["end_ms"] for note in source.observations
        ):
            issues.append(("creative_frame_mismatch", path))

    storyboard = item.get("storyboard", [])
    if not storyboard or any(not _in_bounds(part, path, duration) for part in storyboard):
        issues.append(("creative_storyboard_bounds", path))
    elif item.get("kind") == "opening_test":
        first, tail = storyboard if len(storyboard) == 2 else ({}, {})
        if not first or (
            first["end_ms"] - first["start_ms"] != tail["start_ms"] or tail["end_ms"] != duration
            or not clip["start_ms"] <= first["start_ms"] < first["end_ms"] <= clip["end_ms"]
        ):
            issues.append(("creative_edit_duration", "The opening swap must preserve the original runtime."))
    return issues
