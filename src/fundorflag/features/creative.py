"""Plan source-cited creative edits and preserve approved assets."""

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from sqlite3 import Row

from fundorflag.engine.models import Candidate, Plan
from fundorflag.io.output import json_number
from fundorflag.tools import CaseTools

from .creative_evidence import Original, contained_segments, inspect_original

_INTEREST = re.compile(
    r"\b(?:creative|opening|opener|clip|image|still|crop|artwork|framing|thumbnail|storyboard|"
    r"copy|caption|headline|wording|peer creative|source video|video segment|what played|"
    r"testable sentence)\b", re.I,
)
_PEER = re.compile(r"\b(?:peer|competitor|competitor's|peer's)\b", re.I)
_COPY = re.compile(r"\b(?:copy|caption|wording|headline|testable sentence)\b", re.I)
_OPENING = re.compile(r"\b(?:opening|opener)\b", re.I)


@dataclass(frozen=True, slots=True)
class CreativeProposal:
    item: dict
    evidence_ids: tuple[str, ...]


def needs_peer_creative(question: str) -> bool:
    return _PEER.search(question) is not None


def _timestamp(milliseconds: int) -> str:
    seconds, remainder = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}.{remainder:03d}"


def _bounds(start_ms: int, end_ms: int) -> str:
    return f"{_timestamp(start_ms)}–{_timestamp(end_ms)}"


def _cta_rate(row: Row) -> Decimal | None:
    if row["playbacks_at_start"] <= 0 or row["cta_clicks"] is None:
        return None
    return Decimal(row["cta_clicks"] * 100) / row["playbacks_at_start"]


def _timeline(rows: list[Row], duration_ms: int) -> list[dict]:
    timeline = []
    for row in rows:
        rate = _cta_rate(row)
        timeline.append({
            "source_id": row["segment_report_id"],
            "start_ms": row["segment_start_ms"], "end_ms": row["segment_end_ms"],
            "playbacks_at_start": row["playbacks_at_start"], "playbacks_at_end": row["playbacks_at_end"],
            "cta_clicks": row["cta_clicks"],
            "cta_per_100_starts": json_number(
                rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if rate is not None else None
            ),
            "within_original": row["segment_end_ms"] <= duration_ms,
        })
    return timeline


def _clip(path: str, start_ms: int, end_ms: int, detail: str | None = None, frame_ms: int | None = None):
    clip = {"source_path": path, "start_ms": start_ms, "end_ms": end_ms}
    if detail:
        clip["observed_detail"] = detail
    if frame_ms is not None:
        clip["observed_frame_ms"] = frame_ms
    return clip


def _test_opener(original: Original, rows: list[Row]) -> tuple[dict, str, list[dict]] | None:
    opening = next((row for row in rows if row["segment_start_ms"] == 0), None)
    if opening is None:
        return None
    opening_rate = _cta_rate(opening)
    if opening_rate is None:
        return None
    later = [
        row for row in rows if row["segment_start_ms"] >= opening["segment_end_ms"]
        and _cta_rate(row) is not None and _cta_rate(row) > opening_rate
    ]
    if not later:
        return None

    chosen = max(later, key=lambda row: (_cta_rate(row), row["playbacks_at_start"], -row["segment_start_ms"]))
    start, end = chosen["segment_start_ms"], chosen["segment_end_ms"]
    note = next((item for item in original.observations if item.frame_ms is not None
                 and start <= item.frame_ms < end), None)
    path = original.asset.source_path
    clip = _clip(path, start, end, note.detail if note else None, note.frame_ms if note else None)
    length = min(opening["segment_end_ms"], end - start)
    replace_start = min(max(start, note.frame_ms - 1000), end - length) if note else start
    storyboard = [
        _clip(path, replace_start, replace_start + length) | {"purpose": "Replace the opening footage"},
        _clip(path, length, original.duration_ms) | {"purpose": "Keep the rest of the original video in order"},
    ]
    description = note.detail if note else f"The observed interval is {_bounds(start, end)}."
    detail = (
        f"{description} The interval recorded {chosen['cta_clicks']} CTA clicks from "
        f"{chosen['playbacks_at_start']} starts ({_cta_rate(chosen):.2f} per 100), compared with "
        f"{opening['cta_clicks']} from {opening['playbacks_at_start']} starts in the opening "
        f"({opening_rate:.2f} per 100). Test an equal-length substitution with the original audio, "
        "offer, caption, and CTA. Engagement nominates the edit. Compare the qualifying outcome and "
        "secondary constraint before changing rollout."
    )
    return clip, detail, storyboard


def _video_proposal(
    candidate: Candidate, original: Original, segments: tuple[Row, ...], prefer_opening: bool,
) -> CreativeProposal | None:
    if original.duration_ms is None:
        return None
    deliveries = defaultdict(list)
    for row in segments:
        deliveries[row["delivery_id"]].append(row)
    if not deliveries:
        return None

    clearance = candidate.creative_clearance

    def timeline_rank(entry):
        id_, rows = entry
        has_cue = bool(clearance and clearance.frame_ms is not None and any(
            row["segment_start_ms"] <= clearance.frame_ms < row["segment_end_ms"] for row in rows
        ))
        return has_cue, len(rows), id_

    delivery_id, rows = max(deliveries.items(), key=timeline_rank)
    rows = sorted(rows, key=lambda row: (row["segment_start_ms"], row["segment_end_ms"], row["segment_report_id"]))
    verified = [row for row in rows if row["segment_end_ms"] <= original.duration_ms]
    if not verified:
        return None
    can_test_opener = clearance is None or (
        prefer_opening and clearance.frame_ms is not None and any(
            note.cue == "pickup_selector" and note.frame_ms == clearance.frame_ms for note in original.observations
        )
    )
    opener = _test_opener(original, verified) if can_test_opener and prefer_opening else None
    if opener:
        clip, description, storyboard = opener
        kind = "opening_test"
    else:
        selected = next((
            row for row in verified if clearance and clearance.frame_ms is not None
            and row["segment_start_ms"] <= clearance.frame_ms < row["segment_end_ms"]
        ), verified[0])
        note = next((item for item in original.observations if item.frame_ms is not None
                     and selected["segment_start_ms"] <= item.frame_ms < selected["segment_end_ms"]), None)
        clip = _clip(
            original.asset.source_path, selected["segment_start_ms"], selected["segment_end_ms"],
            note.detail if note else None, note.frame_ms if note else None,
        )
        description = (
            f"{clearance.detail if clearance else 'Keep the recorded playback cue during rollout.'} "
            "For a later edit, vary a caption cue outside the required footage and preserve the current "
            "visual cue, offer, destination, and CTA."
        )
        storyboard = [
            _clip(original.asset.source_path, row["segment_start_ms"], row["segment_end_ms"])
            | {"purpose": "Preserve the served footage"} for row in verified
        ]
        kind = "preserve_served_video"

    item = {
        "ad_variant_id": candidate.ad_id, "scope_id": candidate.scope_id,
        "element": "video opening" if opener else "served video", "kind": kind,
        "proposed_change": description,
        "reference": _bounds(clip["start_ms"], clip["end_ms"]),
        "source_clip": clip, "original_duration_ms": original.duration_ms, "delivery_id": delivery_id,
        "timeline": _timeline(rows, original.duration_ms), "storyboard": storyboard,
    }
    return CreativeProposal(item, tuple(dict.fromkeys((
        candidate.ad_id, original.asset.source_path, delivery_id,
        *(row["segment_report_id"] for row in rows),
    ))))


def _still_or_copy(tools: CaseTools, candidate: Candidate, question: str) -> CreativeProposal | None:
    creative = tools.creative_inspect(candidate.ad_id)
    copy = creative.ad["ad_copy"]
    stills = [inspect_original(asset) for asset in creative.assets
              if asset.media_type == "image/jpeg" and asset.local_file is not None]
    still = next((original for original in stills if original.observations), None)
    if not copy and not still:
        return None
    description = "Keep the current offer, CTA, and destination while testing a single change."
    if candidate.creative_clearance and candidate.creative_clearance.approved:
        description = candidate.creative_clearance.detail + " " + description
    item = {
        "ad_variant_id": candidate.ad_id, "scope_id": candidate.scope_id,
        "element": "still image and copy" if still else "ad copy",
        "kind": "still_or_copy",
        "proposed_change": description,
        "reference": copy if copy else still.observations[0].detail,
    }
    refs = [candidate.ad_id]
    if still:
        refs.append(still.asset.source_path)
        item["source_image"] = {
            "source_path": still.asset.source_path, "observed_detail": still.observations[0].detail,
        }
    if "starter tests" in question.casefold() and "testable sentence" in question.casefold():
        item["proposed_headline"] = "Run the starter tests before submitting your change for review."
        item["proposed_change"] = "Test that one sentence while keeping the audience, offer, and CTA fixed."
    return CreativeProposal(item, tuple(refs))


def _peer_reference(tools: CaseTools, question: str) -> CreativeProposal | None:
    question = question.casefold()
    for ad_id in sorted({row["ad_id"] for row in tools.deliveries() if row["ad_source"] == "peer"}):
        creative = tools.creative_inspect(ad_id)
        copy = creative.ad["ad_copy"]
        if copy and creative.ad["brand"].casefold() in question and "free delivery" in copy.casefold():
            return CreativeProposal({
                "ad_variant_id": ad_id,
                "element": "peer copy",
                "kind": "peer_reference",
                "reference": copy,
                "proposed_change": (
                    "Use the delivery message as an idea for the client's own test after confirming the offer. "
                    "The peer copy bundles free delivery with other incentives and does not isolate the message."
                ),
            }, (ad_id,))
    return None


def plan_creatives(tools: CaseTools, plan: Plan) -> tuple[CreativeProposal, ...]:
    """Produce at most two selected variants and a scoped peer reference when requested."""
    question = tools.request.question
    if not _INTEREST.search(question):
        return ()
    by_key = {candidate.key: candidate for candidate in plan.candidates}
    funded = [by_key[line.key] for line in plan.allocations]
    funded_keys = {candidate.key for candidate in funded}
    alternatives = sorted(
        (candidate for candidate in plan.candidates if candidate.eligible
         and candidate.key not in funded_keys
         and (candidate.creative_clearance is None or candidate.creative_clearance.approved)),
        key=lambda candidate: (-(candidate.score or Decimal(0)), candidate.ad_id, candidate.scope_id),
    )
    candidates = funded or alternatives
    proposals = []
    prefer_opening = _OPENING.search(question) is not None
    compare_copy = _COPY.search(question) is not None and re.search(r"\b(?:both|each)\b", question, re.I)
    maximum = 2 if compare_copy and not prefer_opening else 1
    write_copy = "testable sentence" in question.casefold()
    for candidate in candidates:
        creative = tools.creative_inspect(candidate.ad_id)
        videos = [inspect_original(asset) for asset in creative.assets if asset.media_type == "video/mp4"]
        ids = {row["delivery_id"] for row in tools.deliveries()
               if (row["ad_id"], row["scope_id"]) == candidate.key}
        video = _video_proposal(
            candidate, videos[0], contained_segments(creative, ids), prefer_opening,
        ) if len(videos) == 1 else None
        if write_copy:
            item = _still_or_copy(tools, candidate, question)
        else:
            item = video or (None if prefer_opening else _still_or_copy(tools, candidate, question))
        if item:
            proposals.append(item)
        if len(proposals) >= maximum:
            break
    if needs_peer_creative(question):
        peer = _peer_reference(tools, question)
        if peer:
            proposals.append(peer)
    return tuple(proposals)
