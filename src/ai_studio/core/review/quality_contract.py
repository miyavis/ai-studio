"""Shared review policy, validation and immutable-record utilities."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

from ai_studio.core.cache.render import fingerprint


STAGES = ("anchor", "preview", "image", "tail", "video")
REASONS = ("identity", "composition", "motion", "lip_sync", "artifact", "other")
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv"}


class QualityPending(RuntimeError):
    """A normal review checkpoint; no subsequent render is authorized."""


class QualityConflict(ValueError):
    """A concurrent quality mutation is in progress."""


def enabled(project):
    settings = (project or {}).get("quality", {})
    if not isinstance(settings, dict):
        raise ValueError("quality 必须为对象")
    if "enabled" in settings and not isinstance(settings["enabled"], bool):
        raise ValueError("quality.enabled 必须为布尔值")
    return settings.get("enabled", False)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".quality-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, sort_keys=True, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _read(path, default=None):
    if not Path(path).exists():
        return default
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _stage_id(stage, sid):
    if stage not in STAGES or isinstance(sid, bool) or not isinstance(sid, int):
        raise ValueError("非法候选阶段或镜头编号")
    if (stage == "anchor" and sid != 0) or (stage != "anchor" and sid < 1):
        raise ValueError("anchor 镜号为 0；其他阶段必须为正整数")


def _valid_seed(seed):
    if isinstance(seed, bool) or not isinstance(seed, int) or not 1 <= seed < 2**32:
        raise ValueError("seed 必须在 1..4294967295")
    return seed


def _count(count):
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 3:
        raise ValueError("候选数量必须为 1–3")
    return count


def preview_settings(project):
    cfg = (project or {}).get("quality", {})
    scale = cfg.get("preview_scale", 0.5)
    steps = cfg.get("preview_steps", 20)
    if isinstance(scale, bool) or not isinstance(scale, (float, int)) or not .35 <= scale <= 1:
        raise ValueError("quality.preview_scale 必须在 0.35–1 之间")
    if isinstance(steps, bool) or not isinstance(steps, int) or not 4 <= steps <= 40:
        raise ValueError("quality.preview_steps 必须在 4–40 之间")
    return float(scale), steps


def configure_preview(wf, project):
    scale, steps = preview_settings(project)
    for node in wf.values():
        inputs = node.get("inputs", {})
        if node.get("class_type") == "EmptyLatentImage":
            # Keep 16-pixel grid and intended orientation. No model quality guarantee.
            for dim in ("width", "height"):
                if isinstance(inputs.get(dim), int):
                    inputs[dim] = max(64, round(inputs[dim] * scale / 16) * 16)
        if node.get("class_type") == "KSampler" and isinstance(inputs.get("steps"), int):
            inputs["steps"] = min(inputs["steps"], steps)
    return wf


def context_id(*parts):
    return fingerprint("quality-v1", json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str))


def wait_message(stage, ids):
    return QualityPending(f"{stage} 阶段待选择镜头 {sorted(set(ids))}。运行 python -m ai_studio.cli.review_shots <项目目录> gallery / select 后续跑。")
