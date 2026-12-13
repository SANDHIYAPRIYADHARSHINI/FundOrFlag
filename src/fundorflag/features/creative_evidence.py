"""Inspect original creative files and the source windows tied to deliveries."""

import hashlib
import json
from dataclasses import dataclass
from functools import cache, lru_cache
from importlib.resources import files
from pathlib import Path
from sqlite3 import Row

import av

from fundorflag.tools import CaseTools
from fundorflag.tools.evidence import CreativeAsset, CreativeEvidence


@dataclass(frozen=True, slots=True)
class Observation:
    cue: str
    detail: str
    frame_ms: int | None


@dataclass(frozen=True, slots=True)
class Original:
    asset: CreativeAsset
    duration_ms: int | None
    observations: tuple[Observation, ...]


@dataclass(frozen=True, slots=True)
class Clearance:
    approved: bool
    detail: str
    evidence_ids: tuple[str, ...]
    source_path: str | None = None
    frame_ms: int | None = None


@dataclass(frozen=True, slots=True)
class ClearanceRule:
    phrase: str
    cue: str
    excluded_cue: str | None = None
    maximum_playback_ms: int | None = None


_RULES = (
    ClearanceRule("forward-facing outdoor running", "training_front"),
    ClearanceRule("train rider visibly holding", "train_rider"),
    ClearanceRule("original group-chat problem", "group_chat"),
    ClearanceRule("unpriced bring-your-own-phone", "same_phones", excluded_cue="price_card"),
    ClearanceRule("cast-led opening", "samsung_intro"),
    ClearanceRule("green-sweater discussion shot", "green_sweater"),
    ClearanceRule("actual automation setup dialog", "automation_setup"),
    ClearanceRule("readable example checkout", "checkout_methods"),
    ClearanceRule("light upper and contrasting swoosh", "light_shoe"),
    ClearanceRule("dark device hero", "dark_device"),
    ClearanceRule("general engineering pdf", "general_guide"),
    ClearanceRule("written anchoring safety headline", "safety_headline"),
    ClearanceRule("only the english body copy", "approved_english_caption"),
    ClearanceRule("shared meal table visibly on screen", "meal_table"),
    ClearanceRule("maximum 4-second video slot", "order_ahead", maximum_playback_ms=4000),
    ClearanceRule("working pickup-time choice in the video itself", "pickup_selector"),
)
_APPROVED_FLIPKART_COPY = (
    "New to Flipkart? Check the first-order offer in the app and shop styles that can be delivered to your PIN code."
)


@cache
def _annotations() -> dict:
    path = files(__package__).joinpath("creative_observations.json")
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=128)
def _file_details(path: Path, size: int, modified_ns: int, is_video: bool, annotated: bool):
    digest = None
    if annotated:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    duration_ms = None
    if is_video:
        with av.open(path) as container:
            stream = next(iter(container.streams.video), None)
            if stream is not None and stream.duration is not None and stream.time_base is not None:
                duration_ms = int(stream.duration * stream.time_base * 1000)
    return duration_ms, digest


def inspect_original(asset: CreativeAsset) -> Original:
    """Read video bounds and match reviewed observations to the exact original file."""
    annotated = _annotations().get(asset.source_path)
    path = asset.local_file
    if path is None:
        return Original(asset, None, ())
    try:
        stat = path.stat()
        duration, digest = _file_details(
            path, stat.st_size, stat.st_mtime_ns, asset.media_type == "video/mp4", annotated is not None,
        )
    except (OSError, av.FFmpegError):
        return Original(asset, None, ())
    notes = ()
    if annotated is not None and digest == annotated["sha256"]:
        notes = tuple(Observation(**note) for note in annotated["observations"])
    return Original(asset, duration, notes)


def contained_segments(creative: CreativeEvidence, delivery_ids: set[str]) -> tuple[Row, ...]:
    return tuple(row for row in creative.segments if row["delivery_id"] in delivery_ids)


def observed_in_segments(note: Observation, segments: tuple[Row, ...]) -> bool:
    return note.frame_ms is not None and any(
        row["segment_start_ms"] <= note.frame_ms < row["segment_end_ms"] for row in segments
    )


def creative_clearance(
    tools: CaseTools, ad_id: str, deliveries: list[Row], reason: str,
) -> Clearance | None:
    """Evaluate explicit media conditions recorded in an effective ad limit."""
    rule = next((item for item in _RULES if item.phrase in reason.casefold()), None)
    if rule is None:
        return None

    creative = tools.creative_inspect(ad_id)
    if rule.cue == "approved_english_caption":
        if creative.ad["ad_copy"] == _APPROVED_FLIPKART_COPY:
            return Clearance(True, "The served catalog body copy matches the approved English version.", (ad_id,))
        return Clearance(False, "The served catalog body copy differs from the approved English version.", (ad_id,))

    segments = contained_segments(creative, {row["delivery_id"] for row in deliveries})
    originals = tuple(inspect_original(asset) for asset in creative.assets)
    ids = tuple(dict.fromkeys((
        ad_id, *(original.asset.source_path for original in originals if original.asset.local_file),
        *(row["segment_report_id"] for row in segments),
    )))
    if rule.maximum_playback_ms is not None:
        by_delivery = {}
        for row in segments:
            by_delivery.setdefault(row["delivery_id"], []).append(row)
        if not by_delivery:
            return Clearance(False, "The served window needed to confirm the slot length is unavailable.", ids)
        for rows in by_delivery.values():
            length = max(row["segment_end_ms"] for row in rows) - min(row["segment_start_ms"] for row in rows)
            if length > rule.maximum_playback_ms:
                return Clearance(False, f"The recorded served window exceeds {rule.maximum_playback_ms} ms.", ids)

    for original in originals:
        if original.asset.media_type == "video/mp4":
            if original.duration_ms is None or not deliveries:
                continue
            observations = [
                note for note in original.observations if note.frame_ms is not None
                and 0 <= note.frame_ms < original.duration_ms and observed_in_segments(note, segments)
            ]
        else:
            observations = [note for note in original.observations if note.frame_ms is None]
        if any(note.cue == rule.excluded_cue for note in observations):
            return Clearance(False, "The served window contains a cue excluded by the current handoff.", ids)
        for note in observations:
            if note.cue == rule.cue:
                return Clearance(True, note.detail, ids, original.asset.source_path, note.frame_ms)
    return Clearance(False, "The required cue could not be confirmed in the served asset at the recorded cue window.", ids)


def media_evidence_ids(tools: CaseTools, ad_ids: set[str]) -> set[str]:
    """Resolve catalog media citations from case-scoped ad IDs."""
    return {
        asset.source_path
        for ad_id in ad_ids for asset in tools.creative_inspect(ad_id).assets
        if asset.local_file is not None
    }
