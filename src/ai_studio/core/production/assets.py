"""Opt-in visual asset planning for the offline production pipeline.

Only local, explicitly approved stills enter a reference plan. Control maps
and repairs use files explicitly named on the shot; this module does not
generate assets, upload them, or change a legacy workflow.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

from PIL import Image, ImageFile

from ai_studio.core.media.metadata import measured

from .qwen_visual import ordered_requests

_MAX_IMAGE_BYTES = 64 * 1024 * 1024
_MAX_IMAGE_PIXELS = 32 * 1024 * 1024
_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
_CONTROL_KEYS = ("pose", "depth", "canny")
_CHARACTER_SELECTORS = ("view", "outfit", "expression", "version")
_SCENE_SELECTORS = ("view", "version")


def _text(value, field):
  if not isinstance(value, str) or not value.strip():
    raise ValueError(f"{field} 必须是非空字符串")
  return value.strip()


def _object(value, field):
  if not isinstance(value, dict):
    raise ValueError(f"{field} 必须是对象")
  return value


def _only_keys(value, allowed, field):
  extras = set(value) - set(allowed)
  if extras:
    raise ValueError(f"{field} 不支持字段：{', '.join(sorted(str(key) for key in extras))}")


def _resolve(root, raw):
  path = PureWindowsPath(raw)
  if (path.anchor or ".." in path.parts or not path.parts or "\x00" in raw
      or urlsplit(raw).scheme or any(":" in item for item in path.parts)):
    raise ValueError("素材必须使用工程内相对路径")
  normalized = root.joinpath(*path.parts).resolve()
  if not normalized.is_relative_to(root):
    raise ValueError("素材路径超出工程目录")
  return normalized


def _read_image(root, spec, binding, *, mask=False, require_upright=False, previs_context=None):
  if isinstance(spec, str):
    spec = {"path": spec}
  spec = _object(spec, binding)
  if "approved" in spec and spec["approved"] is not True:
    raise ValueError("素材未获明确批准")
  raw = _text(spec.get("path"), f"{binding}.path")
  path = _resolve(root, raw)
  previs = None
  if previs_context is not None:
    from ai_studio.core.director.previs.binding import verify_previs_binding
    previs = verify_previs_binding(root, raw, path, spec, binding, *previs_context)
  expected_format = _FORMATS.get(path.suffix.lower())
  if expected_format is None or not path.is_file():
    raise ValueError("素材不存在或不是受支持的静态 PNG/JPEG/WebP")
  try:
    with path.open("rb") as handle:
      size = os.fstat(handle.fileno()).st_size
      if not 0 < size <= _MAX_IMAGE_BYTES:
        raise ValueError("素材为空或超过 64 MiB")
      data = handle.read(size + 1)
  except OSError as exc:
    raise ValueError("无法读取素材文件") from exc
  if len(data) != size:
    raise ValueError("素材在读取期间发生变化")
  digest = hashlib.sha256(data).hexdigest()
  if "sha256" in spec:
    pin = spec["sha256"]
    if (not isinstance(pin, str) or len(pin) != 64
        or any(char not in "0123456789abcdefABCDEF" for char in pin)):
      raise ValueError("SHA-256 固定值必须是 64 位十六进制字符串")
    if digest != pin.lower():
      raise ValueError("SHA-256 不匹配，已批准的素材发生变化，请重新审核")

  key = ("production-image", digest, expected_format, mask, require_upright,
         _MAX_IMAGE_PIXELS, Image.MAX_IMAGE_PIXELS, ImageFile.LOAD_TRUNCATED_IMAGES)
  fmt, width, height = measured(key, lambda: _decode_image(data, expected_format, mask, require_upright))
  record = {"binding": binding, "path": path.relative_to(root).as_posix(),
            "sha256": digest, "width": width, "height": height, "format": fmt}
  if previs is not None:
    if (record['path'], record['sha256'], width, height) != (previs['path'], previs['sha256'], previs['width'], previs['height']):
      raise ValueError('previs control differs from the approved manifest or canvas; export and approve again')
    record.update(previs_intent_sha256=previs['intent_sha256'], previs_manifest_sha256=previs['manifest_sha256'])
  if mask:
    record["mask_channel"] = "red"
  return record


def _decode_image(data, expected_format, mask, require_upright):
  try:
    with Image.open(io.BytesIO(data)) as image:
      fmt, (width, height) = image.format, image.size
      if fmt != expected_format or getattr(image, "is_animated", False):
        raise ValueError("素材扩展名与实际格式不符或包含动画")
      if width < 1 or height < 1 or width * height > _MAX_IMAGE_PIXELS:
        raise ValueError("素材像素数超过支持范围")
      if mask and (fmt != "PNG" or image.mode not in ("1", "L")):
        raise ValueError("局部修复遮罩必须是单通道灰度 PNG，白色是编辑区域")
      image.load()
      if require_upright:
        # ComfyUI LoadImage applies EXIF transforms. Preserve the exact
        # approved coordinate system and file hash instead of rotating at upload.
        orientation = image.getexif().get(274, 1)
        if type(orientation) is not int or orientation != 1:
          raise ValueError("EXIF orientation must be absent or 1; normalize image pixels and re-approve")
      if mask:
        minimum, maximum = image.getextrema()
        if minimum != 0 or maximum <= 0:
          raise ValueError("局部修复遮罩须包含黑色保留区和非黑编辑区")
  except (OSError, Image.DecompressionBombError) as exc:
    raise ValueError("素材不是可完整解码的静态图像") from exc

  return fmt, width, height


def _selection(spec, selector_keys, field):
  spec = _object(spec, field)
  _only_keys(spec, selector_keys, field)
  return {key: _text(value, f"{field}.{key}") for key, value in spec.items()}


def _select_ref(root, library, kind, asset_id, selectors, camera_angle, binding, *, strict=False, require_pin=False):
  collection = "characters" if kind == "character" else "scenes"
  cards = _object(library.get(collection, {}), f"visual_assets.{collection}")
  if asset_id not in cards:
    raise ValueError(f"未知资产 {collection}.{asset_id}")
  card = _object(cards[asset_id], f"{collection}.{asset_id}")
  references = card.get("references")
  if not isinstance(references, list):
    raise ValueError(f"{collection}.{asset_id}.references 必须是列表")

  candidates = []
  allowed = _CHARACTER_SELECTORS if kind == "character" else _SCENE_SELECTORS
  for ref in references:
    if isinstance(ref, str):
      ref = {"path": ref}
    ref = _object(ref, f"{collection}.{asset_id} 的参考图")
    if ref.get("approved", card.get("approved")) is not True:
      continue
    meta = {}
    for key in allowed:
      raw = ref.get(key, card.get(key) if key in ("outfit", "version") else None)
      if raw is not None:
        meta[key] = _text(raw, f"{collection}.{asset_id}.{key}")
    if all(meta.get(key, "").casefold() == val.casefold() for key, val in selectors.items()):
      candidates.append((ref, meta))
  if not candidates:
    match_desc = ", ".join(f"{key}={val}" for key, val in selectors.items())
    raise ValueError(f"{collection}.{asset_id} 没有匹配的已批准参考图"
                     + (f"（{match_desc}）" if match_desc else ""))

  if strict and len(candidates) != 1:
    raise ValueError(f"{collection}.{asset_id}: reference slot must select exactly one approved image")
  warning = None
  if camera_angle and "view" not in selectors:
    matches = [item for item in candidates
               if item[1].get("view", "").casefold() == camera_angle.casefold()]
    if matches:
      candidates = matches
    else:
      warning = (f"{collection}.{asset_id} 没有视角 {camera_angle} 的已批准参考；"
                 "暂列首个已批准参考，选择明确视角或补图后重新规划")
  ref, meta = candidates[0]  # The asset list is the explicit priority order.
  if require_pin and "sha256" not in ref:
    raise ValueError("continuity reference requires a SHA-256 pin in the approved visual asset")
  record = _read_image(root, ref, binding, require_upright=strict)
  record.update({"kind": kind, "asset_id": asset_id,
                 "role": "character_identity" if kind == "character" else "scene_reference",
                 **meta})
  return record, warning


def _finish(plan):
  if plan["blocked_reasons"]:
    plan["status"] = "blocked"
  elif plan["warnings"]:
    plan["status"] = "needs_review"
  else:
    plan["status"] = "ready"
  encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
  plan["fingerprint"] = hashlib.sha256(encoded).hexdigest()
  return plan


def plan_assets(project, shot, project_dir):
  """Return a JSON-safe plan with hash-bound image bindings for a single shot.

  Opt in with project.production.enabled. Per-shot options live under
  shot.production.assets; see keys validated below. Unavailable requested
  controls or unapproved/stale references never silently fall back.
  """
  raw_sid = shot.get("shot_id") if isinstance(shot, dict) else None
  sid = raw_sid if type(raw_sid) is int and raw_sid > 0 else None
  plan = {"schema_version": 1, "shot_id": sid, "enabled": False, "refs": [],
          "controls": {}, "source": None, "mask": None, "binding_requirements": [],
          "blocked_reasons": [], "warnings": []}
  try:
    production = _object(project, "project").get("production", {})
    if production is None or production is False:
      return _finish(plan)
    production = _object(production, "project.production")
    enabled = production.get("enabled", False)
    if type(enabled) is not bool:
      raise ValueError("project.production.enabled 必须是布尔值")
    if not enabled:
      return _finish(plan)
    plan["enabled"] = True
    if sid is None:
      raise ValueError("shot_id 必须为正整数")
    root = Path(project_dir).resolve(strict=True)
    if not root.is_dir():
      raise ValueError("工程位置不是目录")
    shot_settings = _object(shot.get("production", {}), "shot.production")
    settings = _object(shot_settings.get("assets", {}), "shot.production.assets")
    _only_keys(settings, ("camera_angle", "characters", "scene", "reference_slots", "controls", "storyboard_frame", "repair"),
               "shot.production.assets")
    if "storyboard_frame" in settings and "repair" in settings:
      raise ValueError("storyboard_frame 与 repair 不可同时设置：它们使用同一个 source 绑定")
    angle = _text(settings["camera_angle"], "camera_angle") if "camera_angle" in settings else None
    if angle:
      plan["camera_angle"] = angle
    cast = shot.get("cast", [])
    if (not isinstance(cast, list) or any(not isinstance(item, str) or not item.strip() for item in cast)
        or len(set(cast)) != len(cast)):
      raise ValueError("shot.cast 必须是无重复的非空角色 ID 列表")
    scene_id = shot.get("scene_id")
    if scene_id is not None:
      scene_id = _text(scene_id, "shot.scene_id")
    char_specs = _object(settings.get("characters", {}), "assets.characters")
    if set(char_specs) - set(cast):
      raise ValueError("assets.characters 仅可为 shot.cast 中的角色指定版本或视角")
    scene_spec = _selection(settings.get("scene", {}), _SCENE_SELECTORS, "assets.scene")
    if scene_spec and not scene_id:
      raise ValueError("指定 assets.scene 视角或版本前须设置 shot.scene_id")
    raw_assets = project.get("visual_assets")
    assets = _object({} if raw_assets is None else raw_assets, "visual_assets")
    from ai_studio.core.director.continuity import resolve_continuity
    continuity, locked_requests = resolve_continuity(project, shot)
    if continuity is not None:
      plan["continuity"] = continuity
      requested = locked_requests
    elif "reference_slots" in settings:
      requested = ordered_requests(settings, cast, scene_id)
    else:
      requested = [("character", name, char_specs.get(name, {}), None) for name in cast]
      if scene_id:
        requested.append(("scene", scene_id, scene_spec, None))
    seen = set()
    for i, (kind, asset_id, spec, role) in enumerate(requested, 1):
      try:
        keys = _CHARACTER_SELECTORS if kind == "character" else _SCENE_SELECTORS
        selectors = _selection(spec, keys, f"assets.{asset_id}")
        record, warning = _select_ref(root, assets, kind, asset_id, selectors,
                                      None if role else angle, f"ref_{i}", strict=bool(role),
                                      require_pin=continuity is not None)
        if role:
          if record["sha256"] in seen:
            raise ValueError("reference slots must use distinct approved image content")
          seen.add(record["sha256"])
          record["reference_role"] = role
      except (ValueError, OSError, RuntimeError) as exc:
        plan["blocked_reasons"].append(f"{kind} {asset_id}: {exc}")
      else:
        plan["refs"].append(record)
        plan["binding_requirements"].append(record["binding"])
        if warning:
          plan["warnings"].append(warning)

    controls = _object(settings.get("controls", {}), "assets.controls")
    _only_keys(controls, _CONTROL_KEYS, "assets.controls")
    for name in _CONTROL_KEYS:
      if name in controls:
        try:
          record = _read_image(root, controls[name], name, require_upright=True,
                               previs_context=(project, shot))
          plan["controls"][name] = record
          plan["binding_requirements"].append(name)
        except (ValueError, OSError, RuntimeError) as exc:
          plan["blocked_reasons"].append(f"{name}: {exc}")
    if "storyboard_frame" in settings:
      plan["source"] = _read_image(root, settings["storyboard_frame"], "source")
      plan["source"]["role"] = "storyboard_frame"
      plan["binding_requirements"].append("source")
    if "repair" in settings:
      repair = _object(settings["repair"], "assets.repair")
      _only_keys(repair, ("source", "mask"), "assets.repair")
      if set(repair) != {"source", "mask"}:
        raise ValueError("局部修复同时需要 source 和 mask")
      for name in ("source", "mask"):
        try:
          plan[name] = _read_image(root, repair[name], name, mask=(name == "mask"), require_upright=True)
          plan["binding_requirements"].append(name)
        except (ValueError, OSError, RuntimeError) as exc:
          plan["blocked_reasons"].append(f"局部修复 {name}: {exc}")
      if plan["source"]:
        plan["source"]["role"] = "repair_source"
      if plan["source"] and plan["mask"]:
        if any(plan["source"][key] != plan["mask"][key] for key in ("width", "height")):
          plan["blocked_reasons"].append("局部修复遮罩和原图尺寸必须一致")
        if plan["source"]["path"] == plan["mask"]["path"]:
          plan["blocked_reasons"].append("局部修复遮罩和原图必须是不同文件")
    dimensions = {(item["width"], item["height"]) for item in plan["controls"].values()}
    if plan["source"]:
      dimensions.add((plan["source"]["width"], plan["source"]["height"]))
    if len(dimensions) > 1:
      plan["blocked_reasons"].append("同镜控制图与局部修复原图必须使用一致的坐标尺寸")
  except (ValueError, TypeError, OSError, RuntimeError) as exc:
    plan["blocked_reasons"].append(str(exc))
  return _finish(plan)
