"""Authored, read-only dialogue timing; never infer or synthesize a performance."""
from __future__ import annotations

from decimal import Decimal
import hashlib
import json
import ntpath
from pathlib import Path, PureWindowsPath
import re
import subprocess

from ai_studio.core.media.metadata import measured


_FIELDS = {"mode", "speaker", "mouth_visible", "audio", "windows"}
_AUDIO_FIELDS = {"path", "sha256", "approved", "offset_seconds", "duration_seconds"}
_AUDIO_FORMATS = {".wav": "wav", ".flac": "flac", ".mp3": "mp3", ".m4a": "mov",
                  ".aac": "aac", ".ogg": "ogg", ".opus": "ogg"}
_SHA256 = re.compile(r"[a-f0-9]{64}\Z")
_ONSCREEN = {"dialogue", "singing"}
_MODES = _ONSCREEN | {"voiceover", "none"}


def _spec(shot):
    production = shot.get("production")
    return production if isinstance(production, dict) and "dialogue" in production else None


def require_legacy_dialogue_safe(shots):
    """The legacy runner would choose a different track, window, or synthesizer."""
    for shot in shots:
        if _spec(shot) is not None:
            raise ValueError(f"shot {shot.get('shot_id')}: production.dialogue is advisory only; "
                             "legacy video execution cannot honor the approved audio/mouth decisions")


def _object(value, fields, label):
    if not isinstance(value, dict) or set(value) - fields:
        raise ValueError(f"dialogue.{label} must be an object with only {', '.join(sorted(fields))}")
    return value


def _label(value, field):
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or len(value) > 160 or not value.isprintable()):
        raise ValueError(f"dialogue.{field} must be a nonempty printable identifier")
    return value


def _seconds(value, field, *, positive=False):
    if type(value) not in (int, float) or not 0 <= value <= 86400 or (positive and value == 0):
        raise ValueError(f"dialogue.{field} must be a valid {'positive' if positive else 'nonnegative'} time")
    return float(value)


def _sum(left, right):
    # Compare authored decimal seconds, not binary float addition at a shot boundary.
    return Decimal(str(left)) + Decimal(str(right))


def _reserved(part):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved() or any(char in '<>"|?*' for char in part)


def _audio_record(value, duration):
    value = _object(value, _AUDIO_FIELDS, "audio")
    if set(value) != _AUDIO_FIELDS or value["approved"] is not True:
        raise ValueError("dialogue.audio requires an explicitly approved path, hash, offset and length")
    raw, sha = value["path"], value["sha256"]
    if not isinstance(raw, str) or not raw or not raw.isprintable() or ":" in raw:
        raise ValueError("dialogue.audio.path must be an approved project-relative audio file")
    path = raw.replace("\\", "/")
    parts = path.split("/")
    if (any(not part or part in (".", "..") or part.rstrip(" .") != part for part in parts)
            or any(_reserved(part) for part in parts)
            or Path(path).suffix.lower() not in _AUDIO_FORMATS):
        raise ValueError("dialogue.audio.path must be a project-relative WAV, FLAC, MP3, M4A, AAC, OGG or Opus file")
    if not isinstance(sha, str) or not _SHA256.fullmatch(sha):
        raise ValueError("dialogue.audio.sha256 must be an exact lowercase SHA-256")
    offset = _seconds(value["offset_seconds"], "audio.offset_seconds")
    length = _seconds(value["duration_seconds"], "audio.duration_seconds", positive=True)
    if length > duration:
        raise ValueError("dialogue.audio.duration_seconds must fit shot.duration; do not pad or retime the source")
    return {"path": path, "sha256": sha, "approved": True, "offset_seconds": offset,
            "duration_seconds": length, "source_duration_seconds": None}


def _windows(raw, duration, audio_length):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 128:
        raise ValueError("dialogue.windows needs 1–128 ordered speaking/singing ranges; split shots at speaker changes")
    windows, previous_end = [], 0.0
    for index, value in enumerate(raw, 1):
        row = _object(value, {"start_seconds", "end_seconds"}, f"windows[{index}]")
        start = _seconds(row.get("start_seconds"), f"windows[{index}].start_seconds")
        end = _seconds(row.get("end_seconds"), f"windows[{index}].end_seconds", positive=True)
        if not previous_end <= start < end <= min(duration, audio_length):
            raise ValueError("dialogue.windows must be sorted, nonoverlapping and within the shot-local approved clip")
        windows.append({"start_seconds": start, "end_seconds": end})
        previous_end = end
    return windows


def normalize_dialogue(project, shot):
    """Normalize opt-in authoring without reading files; return None for legacy shots."""
    production = _spec(shot)
    if production is None:
        return None
    design = _object(production["dialogue"], _FIELDS, "spec")
    mode = design.get("mode")
    if not isinstance(mode, str) or mode not in _MODES:
        raise ValueError("dialogue.mode must be dialogue, singing, voiceover or none")
    cast = shot.get("cast", [])
    if not isinstance(cast, list):
        raise ValueError("dialogue requires a cast list")
    cast = [_label(person, "cast") for person in cast]
    if len(set(cast)) != len(cast):
        raise ValueError("dialogue requires distinct cast IDs")

    onscreen = mode in _ONSCREEN
    visible = design.get("mouth_visible", False)
    if type(visible) is not bool or visible != onscreen:
        raise ValueError("dialogue/singing requires mouth_visible:true; use voiceover when the mouth cannot be seen")
    legacy_sync = shot.get("lip_sync")
    if legacy_sync is not None and (type(legacy_sync) is not bool or legacy_sync != onscreen):
        raise ValueError("dialogue.mode conflicts with shot.lip_sync")
    if mode == "none":
        if set(design) - {"mode", "mouth_visible"} or str(shot.get("narration") or "").strip():
            raise ValueError("dialogue.mode none cannot carry a speaker, narration, audio or speech windows")
        return dict(mode=mode, speaker=None, listeners=[], mouth_visible=False, audio=None, windows=[])

    speaker = _label(design.get("speaker"), "speaker")
    if onscreen and (speaker not in cast or shot.get("no_anchor") is True):
        raise ValueError("dialogue.speaker must be the single visible cast ID; split turns into separate shots")
    legacy_speaker = str(shot.get("speaker") or "").strip()
    if legacy_speaker and legacy_speaker != speaker:
        library = (project or {}).get("visual_assets") or {}
        characters = library.get("characters", {}) if isinstance(library, dict) else None
        if not isinstance(characters, dict):
            raise ValueError("dialogue.speaker aliases require an object visual_assets.characters")
        matches = [person for person in set(cast) | {speaker}
                   if person == legacy_speaker
                   or (isinstance(characters.get(person), dict) and characters[person].get("name") == legacy_speaker)]
        if matches != [speaker]:
            raise ValueError("dialogue.speaker conflicts with the unambiguous shot.speaker identity")
    duration = _seconds(shot.get("duration"), "shot.duration", positive=True)
    audio = _audio_record(design.get("audio"), duration)
    windows = _windows(design.get("windows"), duration, audio["duration_seconds"])
    return dict(mode=mode, speaker=speaker, listeners=[person for person in cast if not onscreen or person != speaker],
                mouth_visible=visible, audio=audio, windows=windows)


def _probe_audio_seconds(path):
    from ai_studio.core.media.utils import ffprobe_bin
    probe = ffprobe_bin()
    if not probe:
        raise FileNotFoundError("ffprobe is required to verify the approved audio interval")
    cmd = [probe, "-v", "error", "-protocol_whitelist", "file",
           "-f", _AUDIO_FORMATS[path.suffix.lower()], "-i", str(path),
           "-show_entries", "stream=codec_type,duration:format=duration", "-of", "json"]
    try:
        result = subprocess.run(cmd, capture_output=True, check=True, timeout=15)
        payload = json.loads(result.stdout)
        streams = payload["streams"]
        audio = [stream for stream in streams if stream.get("codec_type") == "audio"]
        if len(audio) != 1:
            raise ValueError("exactly one existing audio stream is required")
        raw = audio[0].get("duration")
        if raw in (None, "N/A") and len(streams) == 1:
            raw = payload.get("format", {}).get("duration")
        return _seconds(float(raw), "audio.source_duration_seconds", positive=True)
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError("cannot verify a duration for one local audio stream") from exc


def _file_version(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _verify_audio(project_dir, audio):
    root = Path(project_dir).resolve(strict=True)
    path = (root / audio["path"]).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("approved audio must be a regular file within the project")
    before = _file_version(path)
    if not 0 < before[2] <= 1024 ** 3:
        raise ValueError("approved audio must be nonempty and no larger than 1 GiB")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    sha = digest.hexdigest()
    if sha != audio["sha256"]:
        raise ValueError("approved audio SHA-256 differs; re-approve before review")
    from ai_studio.core.media.utils import ffprobe_bin
    probe = ffprobe_bin()

    def measure():
        seconds = _seconds(_probe_audio_seconds(path), "audio.source_duration_seconds", positive=True)
        if _file_version(path) != before:
            raise ValueError("approved audio changed during verification; re-approve before review")
        return seconds

    key = ("dialogue", path, before, sha, probe, _file_version(Path(probe)) if probe else None)
    duration = measured(key, measure)
    if _file_version(path) != before or (root / audio["path"]).resolve(strict=True) != path:
        raise ValueError("approved audio changed during verification; re-approve before review")
    if _sum(audio["offset_seconds"], audio["duration_seconds"]) > Decimal(str(duration)):
        raise ValueError("approved audio interval ends outside the verified audio stream")
    return {**audio, "source_duration_seconds": duration}


def _camera_review(shot, plan):
    if not plan["mouth_visible"]:
        return []
    camera = shot["production"].get("camera")
    camera = camera if isinstance(camera, dict) else {}
    if (camera.get("view") in ("back", "pov", "side", "over_shoulder")
            or camera.get("shot_size") in ("establishing", "wide", "full", "insert")
            or camera.get("angle") in ("overhead", "ground_level")
            or not camera.get("view") or not camera.get("shot_size")):
        return [{"severity": "warning", "code": "mouth_visibility_review",
                 "message": "Authored camera may hide or shrink the active mouth: check the frame, "
                            "choose a clear front/three-quarter close shot, or use voiceover."}]
    return []


def _coverage(plan):
    """Suggest coverage, not fabricated 3-D camera positions or new shot IDs."""
    if not plan["mouth_visible"]:
        return {}
    actor = plan["speaker"]
    return {
        "active": {"subject": actor, "shot_size": "medium_close", "view": "three_quarter", "lip_sync": True},
        "reverse_reactions": [{"subject": person, "lip_sync": False} for person in plan["listeners"]],
        "note": ("Keep the established screen direction; split a change of speaker into a new shot "
                 "with its own approved clip. Do not play the same line through a listener."),
    }


def _blocked(code, message):
    return {"status": "blocked", "binding_status": "advisory_only", "mode": None, "speaker": None,
            "mouth_visible": None, "listeners": [], "audio": None, "windows": [], "coverage": {},
            "prompt_direction": "", "findings": [{"severity": "blocked", "code": code, "message": message}]}


def plan_dialogue(project, shot, project_dir=None):
    """Prepare review evidence only. 'ready' means planned, never bound/renderable."""
    from ai_studio.core.prompts.h3.pika import authored_dialogue_direction

    try:
        plan = normalize_dialogue(project, shot)
    except ValueError as exc:
        return _blocked("invalid_dialogue", str(exc))
    if plan is None:
        return None
    findings = _camera_review(shot, plan)
    if plan["audio"] is not None:
        if project_dir is None:
            findings.append({"severity": "warning", "code": "audio_not_checked",
                             "message": "Audio file and duration need verification inside the project."})
        else:
            try:
                plan["audio"] = _verify_audio(project_dir, plan["audio"])
                # Managed director voice candidates carry author/approval scope.
                # User-provided legacy paths retain their existing audio checks.
                if plan["audio"]["path"].casefold().startswith("output/tts/director/"):
                    from ai_studio.core.project.director_voice import require_voice_binding
                    require_voice_binding(project_dir, project, shot, plan)
            except (OSError, RuntimeError, ValueError) as exc:
                findings.append({"severity": "blocked", "code": "audio_unverified", "message": str(exc)})
    status = ("blocked" if any(f["severity"] == "blocked" for f in findings)
              else "needs_review" if findings else "ready")
    return {**plan, "status": status, "binding_status": "advisory_only", "findings": findings,
            "coverage": _coverage(plan),
            "prompt_direction": (authored_dialogue_direction(plan["mode"], plan["speaker"], plan["listeners"])
                                 if status != "blocked" else "")}



def plan_project_dialogue(project_dir, shot_id):
    """Read one local project and plan its authored shot without visual route discovery."""
    try:
        if type(shot_id) is not int or shot_id < 1:
            raise ValueError("shot_id must be a positive integer")
        root = Path(project_dir).resolve(strict=True)
        path = (root / "project.json").resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("project.json must be a local project file")
        with path.open("rb") as handle:
            raw = handle.read((8 << 20) + 1)
        if len(raw) > 8 << 20:
            raise ValueError("project.json exceeds 8 MiB")
        project = json.loads(raw.decode("utf-8-sig"))
        shots = project.get("shots") if isinstance(project, dict) else None
        ids = [shot.get("shot_id") if isinstance(shot, dict) else None for shot in shots] if isinstance(shots, list) else []
        if not all(type(sid) is int and sid > 0 for sid in ids) or len(set(ids)) != len(ids) or shot_id not in ids:
            raise ValueError("project.shots must contain the requested unique positive shot_id")
    except (OSError, RuntimeError, ValueError) as exc:
        return _blocked("invalid_project", str(exc))
    plan = plan_dialogue(project, shots[ids.index(shot_id)], root)
    return {"shot_id": shot_id, **(plan if plan is not None else
                                  _blocked("dialogue_not_configured", "shot has no production.dialogue plan"))}
