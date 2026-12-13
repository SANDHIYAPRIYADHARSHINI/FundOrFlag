"""Render a source-cited opening test while retaining the original audio."""

from pathlib import Path
from subprocess import run
from tempfile import NamedTemporaryFile

from fundorflag.tools.evidence import CreativeAsset

from .creative_evidence import inspect_original


def _seconds(milliseconds: int) -> str:
    whole, fraction = divmod(milliseconds, 1000)
    return f"{whole}.{fraction:03d}"


def render_opening_test(dataset: Path, recommendation: dict, output: Path) -> Path:
    """Replace the opening frames, keeping the original relative runtime and audio."""
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError as error:
        raise ValueError("Install the optional render dependency to export a test edit.") from error

    if recommendation.get("kind") != "opening_test":
        raise ValueError("Choose a recommendation containing an opening test.")
    pattern = recommendation["storyboard"]
    if len(pattern) != 2:
        raise ValueError("Opening tests require an opening replacement and the original tail.")
    first, tail = pattern
    dataset = dataset.resolve()
    output = output.resolve()
    asset = (dataset / first["source_path"]).resolve()
    if not asset.is_relative_to(dataset / "media") or asset.suffix.lower() != ".mp4" or not asset.is_file():
        raise ValueError("The recipe needs an original MP4 under the dataset media directory.")
    if output.is_relative_to(dataset) or output.suffix.lower() != ".mp4":
        raise ValueError("Write the test edit to a new MP4 outside the dataset.")

    source_path = first["source_path"]
    original = inspect_original(CreativeAsset(source_path, "video/mp4", asset))
    measured = original.duration_ms
    bounds = recommendation["source_clip"]
    if (
        measured is None or recommendation["original_duration_ms"] != measured
        or tail["source_path"] != source_path or bounds["source_path"] != source_path
        or not 0 <= bounds["start_ms"] <= first["start_ms"] < first["end_ms"] <= bounds["end_ms"] <= measured
        or not 0 < tail["start_ms"] < tail["end_ms"] == measured
        or first["end_ms"] - first["start_ms"] != tail["start_ms"]
    ):
        raise ValueError("The recipe does not fit the original video timeline.")

    opening_start, opening_end = _seconds(first["start_ms"]), _seconds(first["end_ms"])
    tail_start = _seconds(tail["start_ms"])
    graph = (
        "[0:v:0]setpts=PTS-STARTPTS,split=2[opening][tail];"
        f"[opening]trim=start={opening_start}:end={opening_end},setpts=PTS-STARTPTS[first];"
        f"[tail]trim=start={tail_start},setpts=PTS-STARTPTS[rest];"
        "[first][rest]concat=n=2:v=1:a=0,pad=ceil(iw/2)*2:ceil(ih/2)*2[out]"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, suffix=".mp4", delete=False) as handle:
        pending = Path(handle.name)
    try:
        run([
            get_ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(asset), "-filter_complex", graph, "-map", "[out]", "-map", "0:a?",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(pending),
        ], check=True)
        pending.replace(output)
    finally:
        pending.unlink(missing_ok=True)
    return output
