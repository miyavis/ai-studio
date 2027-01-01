"""Read-only near-silence measurements on an already verified delivery mix."""
from __future__ import annotations

from pathlib import Path
import re

from ai_studio.core.media.utils import run_ffmpeg


_MAX_DURATION = 3600  # The production delivery limit, in seconds.
_MIN_SILENCE = 0.8
_NOISE_DB = -50
# FFmpeg builds log either the filter class or its generated instance name.
_SILENCE_EVENT = re.compile(
    r"^\[(?:silencedetect|Parsed_silencedetect_\d+) @ [^\]\r\n]+\][ \t]*"
    r"silence_(start|end):\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\b", re.M
)
_NO_STREAM = re.compile(r"Stream map ['\"](?:0:a:0)?['\"] matches no streams\.")


def _unavailable(reason: str) -> dict:
    return {"status": "unavailable", "intervals": [], "reason": reason}


def _intervals(log: str, duration: float) -> list[dict]:
    intervals = []
    start = None
    events = _SILENCE_EVENT.findall(log)
    if len(events) != len(re.findall(r"(?m)^\[.*?\]\s*silence_(?:start|end):", log)):
        raise ValueError("Unrecognized silence event")
    for event, raw in events:
        timestamp = min(duration, max(0.0, float(raw)))
        if event == "start":
            if start is not None:
                raise ValueError("Overlapping silence starts")
            start = timestamp
        else:
            if start is None or timestamp < start:
                raise ValueError("Unpaired silence end")
            if timestamp - start >= _MIN_SILENCE - .001:
                intervals.append({"start": round(start, 3), "end": round(timestamp, 3)})
            start = None
    if start is not None:
        raise ValueError("Unpaired silence start")
    return intervals


def analyze_audio(path: Path, *, duration: float) -> dict:
    """Measure all-channel quiet intervals of at least 0.8 s below -50 dBFS.

    The caller authenticates the local MP4 and video duration. Delivery has one
    mix track. This signal supports human review and does not judge sound quality.
    """
    if type(duration) not in (int, float) or not 0 < duration <= _MAX_DURATION:
        return _unavailable("invalid_duration")
    if path.suffix.lower() != ".mp4":
        return _unavailable("unsupported_container")

    # Timestamp gaps and a shorter audio track are silent during playback. Keep
    # all channels separate so a stereo mix with opposite phases stays audible.
    filters = (f"aresample=async=1:first_pts=0,apad=whole_dur={duration:.6f},"
               f"atrim=duration={duration:.6f},"
               f"silencedetect=n={_NOISE_DB}dB:d={_MIN_SILENCE}")
    try:
        result = run_ffmpeg([
            "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-xerror",
            "-abort_on", "empty_output", "-protocol_whitelist", "file",
            "-threads", "1", "-filter_threads", "1", "-f", "mov", "-enable_drefs", "0",
            "-i", str(path), "-map", "0:a:0", "-vn", "-sn", "-dn", "-af", filters,
            "-progress", "pipe:1", "-f", "null", "-",
        ], timeout=30, check=False)
    except FileNotFoundError:
        return _unavailable("ffmpeg_unavailable")
    except TimeoutError:
        return _unavailable("audio_timeout")
    except OSError:
        return _unavailable("audio_decode_failed")

    log = result.stderr or ""
    if result.returncode:
        reason = "no_audio_stream" if _NO_STREAM.search(log) else "audio_decode_failed"
        return _unavailable(reason)
    # Require complete output: a decode that terminates early cannot support a
    # measured result, even when silencedetect emits no interval.
    progress = result.stdout or ""
    times = re.findall(r"^out_time_us=(\d+)\s*$", progress, re.M)
    if not progress.rstrip().endswith("progress=end") or not times or abs(int(times[-1]) / 1_000_000 - duration) > .05:
        return _unavailable("incomplete_audio_measurement")
    try:
        intervals = _intervals(log, duration)
    except ValueError:
        return _unavailable("incomplete_audio_measurement")
    return {"status": "measured", "intervals": intervals}
