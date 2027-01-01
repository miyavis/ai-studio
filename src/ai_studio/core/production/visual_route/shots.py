"""Resolve shot timing, cost estimates, scalar bindings and reviewed camera controls."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import math
from pathlib import PureWindowsPath
import re

from ai_studio.core.comfy.h3_grid import DIRECTOR_MIN_EDIT_SECONDS, uses_director_h3_timing
from .graph import _CONTROL_SCALARS
from .inputs import _canonical, _contained, _need, _number, _obj, _text


_CATEGORIES = {"dialogue", "action", "establishing", "climax", "mv", "standard"}


def _classify(project, shot, prod, settings):
    explicit = settings.get("shot_type", shot.get("shot_type"))
    if explicit is not None:
        _need(isinstance(explicit, str) and explicit in _CATEGORIES, "unrecognized shot_type")
        return explicit, "explicit shot_type"
    if shot.get("is_climax") is True:
        return "climax", "shot.is_climax=true"
    if shot.get("no_anchor") is True or shot.get("cast") == [] and shot.get("scene_id"):
        return "establishing", "no_anchor or scene-only cast"
    options = _obj(settings.get("assets", {}), "shot.production.assets")
    if shot.get("action") or _obj(options.get("controls", {}), "controls").get("pose"):
        return "action", "action metadata or requested pose control"
    kind = prod.get("kind", project.get("production_kind"))
    if kind == "mv":
        return "mv", "production kind is mv"
    if shot.get("lip_sync") is True or shot.get("narration") and shot.get("speaker"):
        return "dialogue", "lip_sync or speaker and narration"
    return "standard", "no explicit special shot metadata"


def _timing(project, shot, prod, settings):
    fps = _number(prod.get("fps", project.get("fps", 24)), "fps")
    _need(fps <= 240, "fps exceeds 240")
    shots = project.get("shots", [shot])
    _need(isinstance(shots, list), "project.shots must be a list")
    sid = shot["shot_id"]
    ids = [_obj(s, "shot").get("shot_id") for s in shots]
    _need(all(type(i) is int and i > 0 for i in ids) and len(set(ids)) == len(ids) and sid in ids,
          "shots must have unique positive integer IDs")
    shots = sorted(shots, key=lambda item: item["shot_id"])  # same canonical order as ai_studio.core.review.storyboard
    ids = [item["shot_id"] for item in shots]
    durations = [Decimal(str(_number(s.get("duration"), "shot.duration"))) for s in shots[:ids.index(sid)]]
    start = sum(durations, Decimal(0))
    duration = _number(shot.get("duration"), "shot.duration")
    def frame(t):
        return int((t * Decimal(str(fps))).to_integral_value(rounding=ROUND_HALF_UP))
    begin, end = frame(start), frame(start + Decimal(str(duration)))
    _need(end > begin, "shot shorter than one frame at project fps")
    if uses_director_h3_timing(project):
        _need(duration >= DIRECTOR_MIN_EDIT_SECONDS and end - begin >= DIRECTOR_MIN_EDIT_SECONDS * fps,
              "导演 H3 剪辑时槽不得短于 1.5 秒")
    result = {"duration": duration, "fps": fps, "start_frame": begin, "end_frame": end, "frames": end - begin}
    # Only annotate supplied editorial points. Never infer beats or open a soundtrack.
    markers = _obj(prod.get("timeline", {}), "production.timeline").get("markers", [])
    _need(isinstance(markers, list) and len(markers) <= 10000, "invalid timeline marker list")
    result["markers"] = []
    for raw in markers:
        marker = _obj(raw, "timeline marker")
        at = frame(Decimal(str(_number(marker.get("time"), "marker.time", zero=True))))
        label = _text(marker.get("label"), "marker.label")
        if begin <= at < end:
            result["markers"].append({"label": label, "frame": at, "offset_frame": at - begin})
    result["markers"].sort(key=lambda marker: marker["frame"])
    return result


def _estimate(wf):
    cfg = _obj(wf.get("estimate", {}), "estimate")
    out = {"gpu_seconds": None, "cost": None, "currency": None, "basis": "unknown"}
    for field in ("gpu_seconds", "cost"):
        if cfg.get(field) is not None:
            out[field] = _number(cfg[field], f"estimate.{field}", zero=True)
    if out["cost"] is not None:
        currency = _text(cfg.get("currency"), "estimate.currency")
        _need(bool(re.fullmatch("[A-Z]{3}", currency)), "currency must be an uppercase ISO code")
        out["currency"] = currency
    if any(out[k] is not None for k in ("cost", "gpu_seconds")):
        out["basis"] = "explicit workflow estimate; not measured"
    return out


def _scalar(label, project, shot, settings, timing, default=None):
    if label in _CONTROL_SCALARS:
        value = settings.get(label, shot.get(label, project["production"].get(label, default)))
        _need(type(value) in (int, float) and math.isfinite(value), f"invalid {label}")
        return value
    if label in ("frames", "fps", "duration"):
        return timing[label]
    if label == "prompt":
        return _text(settings.get("prompt", shot.get("keyframe_t2i_prompt")), "visual prompt")
    if label == "negative_prompt":
        return _text(settings.get(label, project.get(label)), "negative_prompt")
    value = settings.get(label, shot.get(label, project["production"].get(label)))
    if label == "seed" and value is None:
        value = int(_canonical({"shot_id": shot["shot_id"], "title": project.get("title", "")})[:12], 16)
    _need(type(value) is int and (value >= 0 if label == "seed" else value > 0), f"invalid {label}")
    return value


def _check_previs_controls(root, project, shot, assets):
    """Revalidate reserved previs controls at the route boundary, even with a cached asset plan."""
    from ai_studio.core.director.previs.binding import verify_previs_binding, _reserved

    def raw_path(spec):
        return spec.get("path") if isinstance(spec, dict) else spec

    def in_namespace(raw):
        if not isinstance(raw, str):
            return False
        if _reserved(PureWindowsPath(raw).parts):
            return True
        try:
            return _reserved(_contained(root, raw).relative_to(root).parts)
        except (ValueError, OSError, RuntimeError):
            return False  # Existing ordinary-path validation remains in charge.

    settings = shot.get("production", {}).get("assets", {})
    controls = settings.get("controls", {}) if isinstance(settings, dict) else {}
    for label in ("pose", "depth", "canny"):
        record = assets.get(label, {})
        spec = controls.get(label) if isinstance(controls, dict) else None
        raw = raw_path(spec)
        if not (any(k in record for k in ("previs_intent_sha256", "previs_manifest_sha256"))
                or in_namespace(record.get("path")) or in_namespace(raw)):
            continue
        _need(isinstance(spec, dict) and isinstance(raw, str),
              f"{label}: previs control requires its current explicitly approved spec")
        verified = verify_previs_binding(root, raw, _contained(root, raw), spec, label, project, shot)
        _need(verified is not None and all(record.get(k) == verified[k2] for k, k2 in (
            ("path", "path"), ("sha256", "sha256"), ("width", "width"), ("height", "height"),
            ("previs_intent_sha256", "intent_sha256"), ("previs_manifest_sha256", "manifest_sha256"))),
            f"{label}: cached previs control differs from current intent or manifest; re-plan and approve again")


def _independent_camera_negative(graph, link, positive_encoder):
    """Only accept negative-conditioning ports whose text is known to be independent.

    Unknown/combined conditioning can transitively carry the edited positive
    encoder. Fail closed on it for opted-in still direction; ordinary routes
    retain their existing graph rules.
    """
    if not isinstance(link, list):
        return False
    nid, slot = link  # _graph_checks has already validated graph links.
    node = graph[nid]
    fields = node["inputs"]
    if node["class_type"] == "TextEncodeQwenImage21":
        return slot == 1 and isinstance(fields.get("negative_prompt"), str)
    return (nid != positive_encoder and slot == 0 and node["class_type"] == "CLIPTextEncode"
            and isinstance(fields.get("text"), str))
