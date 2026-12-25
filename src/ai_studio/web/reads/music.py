"""Project-local music and editable timeline read evidence, without dispatch."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import re

from . import paths

_CANDIDATE = re.compile(r"output/music/candidates/([a-f0-9]{32})\.[a-z0-9]{2,4}\Z")
_SHA = re.compile(r"[a-f0-9]{64}\Z")
_ERRORS = (OSError, ValueError, RuntimeError, KeyError, TypeError)


def is_candidate_path(path):
    return isinstance(path, str) and bool(_CANDIDATE.fullmatch(path))


def audio_input(root, rel):
    """Digest a known, non-candidate local audio stream for explicit import."""
    from .model import open_media
    rel = paths.relative(rel)
    if Path(rel).suffix.lower() not in {".wav", ".flac", ".mp3"} or rel.casefold().startswith("output/music/"):
        raise paths.ReadBoundary("只可导入项目内常规来源音频，不可重复导入候选")
    digest = hashlib.sha256()
    with open_media(root, rel) as (handle, info):
        if info.st_size > 128 << 20:
            raise paths.ReadBoundary("导入音频超过工作台上限")
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return {"relpath": rel, "sha256": digest.hexdigest(), "size": info.st_size}


def _valid_audio(root, row):
    path = row.get("relpath")
    match = _CANDIDATE.fullmatch(path) if isinstance(path, str) else None
    digest = row.get("sha256")
    if (not match or match[1] != row.get("candidate_id") or paths.media_kind(path) != "audio"
            or not isinstance(digest, str) or not _SHA.fullmatch(digest)):
        return False
    try:
        with paths.open_media_file(root, path, {path}) as (_, info):
            return info.st_size <= 128 << 20
    except _ERRORS:
        return False


def permit_candidate_media(root, rel, expected_sha256):
    """Candidate namespace is not a blanket permission to serve arbitrary files."""
    from ai_studio.core.music import status
    if not isinstance(expected_sha256, str) or not _SHA.fullmatch(expected_sha256):
        raise paths.ReadBoundary("试听候选必须绑定确切媒体摘要")
    for row in status(root).get("candidates", []):
        if (row.get("state") == "ready" and row.get("relpath") == rel
                and row.get("sha256") == expected_sha256 and _valid_audio(root, row)):
            return
    raise paths.ReadBoundary("音频未绑定到当前可读的音乐候选回执")


def _rows(root, native):
    result = []
    for raw in native.get("candidates", [])[:100]:
        if not isinstance(raw, dict):
            continue
        cid = raw.get("candidate_id")
        if not isinstance(cid, str) or not re.fullmatch(r"[a-f0-9]{32}", cid):
            continue
        fields = ("candidate_id", "route_id", "state", "seed", "mode", "stale", "lora", "lora_evidence")
        row = {key: raw[key] for key in fields if key in raw}
        pending = raw.get("pending_sha256")
        if raw.get("state") in {"submitted", "unconfirmed"} and isinstance(pending, str) and _SHA.fullmatch(pending):
            row["pending_sha256"] = pending
        if raw.get("state") == "ready" and _valid_audio(root, raw):
            row.update({key: raw[key] for key in ("relpath", "sha256")})
            duration = raw.get("duration")
            if type(duration) in (int, float) and math.isfinite(duration) and duration > 0:
                row["duration"] = duration
        result.append(row)
    return result


def music_view(root, problems):
    if "music" in problems:
        return {"status": "blocked", "candidates": [], "routes": [], "selected": None,
                "reason": "音乐回执或媒体路径不可安全读取"}
    from ai_studio.core.music import status
    try:
        native = status(root)
        rows = _rows(root, native)
        selected = native.get("selected")
        if isinstance(selected, dict) and _valid_audio(root, selected):
            selected = {key: selected[key] for key in
                        ("candidate_id", "approval_id", "route_id", "relpath", "duration", "sha256", "mode")
                        if key in selected}
        else:
            selected = None
        # Observing the catalog does not perform capability or license preflight.
        routes = [{k: route[k] for k in ("route_id", "label", "modes", "license_url", "weights",
                                         "template_url", "duration_semantics", "weights_url", "max_seconds", "lora_supported") if k in route}
                  for route in native.get("routes", [])[:32] if isinstance(route, dict)]
        return {"status": "approved" if selected else "ready", "candidates": rows,
                "routes": routes, "selected": selected, "reason": native.get("selection_error"),
                "active_approval_id": native.get("active_approval_id")}
    except _ERRORS:
        return {"status": "blocked", "candidates": [], "routes": [], "selected": None,
                "reason": "无法复核音乐候选或当前锁定版本"}


def timeline_view(root, project, problems):
    from ai_studio.core.music_timeline import is_music_timeline, timeline_status
    if not is_music_timeline(project):
        return {"status": "disabled", "timeline": None}
    if {"music", "music_timeline"}.intersection(problems):
        return {"status": "blocked", "timeline": None, "reason": "音乐或时间轴证据不可安全读取"}
    try:
        return timeline_status(root)
    except _ERRORS:
        return {"status": "blocked", "timeline": None, "reason": "无法核对当前音乐时间轴"}
