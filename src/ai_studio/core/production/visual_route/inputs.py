"""Validate and bind hash-pinned visual assets and project-relative files."""
from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path, PureWindowsPath
import re

from PIL import Image

from ..image_contract import display_size


_ASSET = re.compile(r"(?:source|mask|pose|depth|canny|ref_[1-9][0-9]*)\Z")
_HASH = re.compile(r"[a-fA-F0-9]{64}\Z")
_EXTENSIONS = {"image": {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"},
               "video": {".mp4": "mp4", ".webm": "webm"}}
_MAX_IMAGE = 64 << 20
_MAX_OUTPUT = 256 << 20


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _obj(value, label):
    _need(isinstance(value, dict), f"{label} must be an object")
    return value


def _text(value, label):
    _need(isinstance(value, str) and value.strip(), f"missing {label}")
    return value.strip()


def _number(value, label, *, zero=False):
    _need(not isinstance(value, bool) and isinstance(value, (int, float))
          and math.isfinite(value) and (value >= 0 if zero else value > 0), f"invalid {label}")
    return value


def _relative(raw):
    label = _text(raw, "relative path")
    path = PureWindowsPath(label)
    _need(path.parts and not path.anchor and ".." not in path.parts
          and not any(":" in part or "\x00" in part for part in path.parts), "unsafe relative path")
    return Path(*path.parts)


def _contained(root, raw):
    path = (root / _relative(raw)).resolve()
    _need(path.is_relative_to(root), "path escapes its root")
    return path


def _read(path, maximum):
    _need(path.is_file(), f"missing file: {path.name}")
    with path.open("rb") as handle:
        data = handle.read(maximum + 1)
    _need(0 < len(data) <= maximum, f"invalid file size: {path.name}")
    return data


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(obj):
    return _digest(json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                              separators=(",", ":")).encode())


def _binding_assets(plan, sid):
    _obj(plan, "asset plan")
    _need(plan.get("schema_version") == 1 and plan.get("shot_id") == sid, "asset plan belongs to another shot or schema")
    _need(plan.get("status") == "ready", "assets require review: " + str(plan.get("blocked_reasons") or plan.get("warnings")))
    records = [*plan.get("refs", []), *_obj(plan.get("controls", {}), "controls").values()]
    records += [plan[k] for k in ("source","mask") if plan.get(k) is not None]
    found = {}
    for record in records:
        _obj(record, "asset record")
        key = record.get("binding")
        _need(isinstance(key, str) and _ASSET.fullmatch(key) and key not in found, "invalid or duplicate asset binding")
        _need(_HASH.fullmatch(_text(record.get("sha256"), key + ".sha256")), f"invalid digest for {key}")
        found[key] = record
    _need(set(plan.get("binding_requirements", [])) == set(found), "missing required asset binding")
    return found


def _asset_path(root, record):
    path = _contained(root, record.get("path"))
    _need(path.suffix.lower() in _EXTENSIONS["image"], "only still image assets supported")
    return path


def _check_image(data, suffix, record=None):
    with Image.open(io.BytesIO(data)) as im:
        _need(im.format == _EXTENSIONS["image"].get(suffix) and getattr(im, "n_frames", 1) == 1,
              "not a supported still image")
        _need(0 < im.width * im.height <= 32 * 1024 * 1024, "image exceeds pixel limit")
        if record is not None:
            _need(im.width == record.get("width", im.width) and im.height == record.get("height", im.height),
                  "asset dimensions differ from asset plan")
        im.load()
        return display_size(im)


def _asset_bytes(root, record):
    path = _asset_path(root, record)
    data = _read(path, _MAX_IMAGE)
    _need(_digest(data) == record["sha256"].lower(), f"asset changed: {record['binding']}")
    _check_image(data, path.suffix.lower(), record)
    return data
