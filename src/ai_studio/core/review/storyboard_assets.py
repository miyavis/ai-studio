"""Storyboard asset paths, approved references and continuity diagnostics."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path, PureWindowsPath


_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})


def _inside(root: Path, value: str | Path) -> Path:
  """Resolve a project-relative path; reject escaping via '..' or symlinks."""
  root = Path(root).resolve()
  path = Path(value)
  win = PureWindowsPath(str(value))
  if path.is_absolute() or win.anchor or ".." in path.parts or ".." in win.parts:
    raise ValueError(f"只允许工程内相对路径：{value}")
  # Project files also travel between Windows and POSIX.
  path = root.joinpath(*win.parts).resolve()
  if not path.is_relative_to(root):
    raise ValueError(f"路径超出工程目录：{value}")
  return path


def _ordered_shots(project: dict) -> list[dict]:
  if not isinstance(project, dict):
    raise ValueError("工程根节点必须为 JSON 对象")
  shots = project.get("shots")
  if not isinstance(shots, list) or not shots:
    raise ValueError("project.shots 必须是非空列表")
  seen = set()
  for shot in shots:
    if not isinstance(shot, dict):
      raise ValueError("shot 必须是对象")
    sid = shot.get("shot_id")
    if type(sid) is not int or sid <= 0 or sid in seen:
      raise ValueError(f"shot_id 必须为不重复的正整数：{sid}")
    seen.add(sid)
  return sorted(shots, key=lambda s: s["shot_id"])


def _duration(value) -> float:
  if isinstance(value, bool):
    raise ValueError("镜头时长必须为有限正数")
  try:
    number = float(value)
  except (TypeError, ValueError, OverflowError) as exc:
    raise ValueError("镜头时长必须为有限正数") from exc
  if not math.isfinite(number) or number <= 0:
    raise ValueError("镜头时长必须为有限正数")
  return number


def _assets(project: dict) -> dict:
  assets = project.get("visual_assets")
  if assets is None:
    return {}
  if not isinstance(assets, dict):
    raise ValueError("visual_assets 必须是对象")
  for collection in ("characters", "scenes"):
    items = assets.get(collection, {})
    if not isinstance(items, dict):
      raise ValueError(f"visual_assets.{collection} 必须按 ID 定义对象")
  return assets


def _check_pin(ref, path):
  """An optional SHA-256 pin binds approval to the exact reviewed file."""
  if isinstance(ref, dict) and "sha256" in ref:
    pin = ref["sha256"]
    if (not isinstance(pin, str) or len(pin) != 64 or
        any(ch not in "0123456789abcdefABCDEF" for ch in pin)):
      raise ValueError("参考图 sha256 必须为 64 位十六进制字符串")
    if _hash_file(path) != pin.lower():
      raise ValueError("已批准参考图内容已改变，请重新审核")


def _shot_asset_ids(shot: dict) -> list[tuple[str, str]]:
  cast = shot.get("cast", [])
  if not isinstance(cast, list) or any(not isinstance(v, str) or not v.strip() for v in cast):
    raise ValueError("shot.cast 必须是角色 ID 字符串列表")
  if len(set(cast)) != len(cast):
    raise ValueError("shot.cast 含重复角色 ID")
  scene = shot.get("scene_id")
  if scene is not None and (not isinstance(scene, str) or not scene.strip()):
    raise ValueError("shot.scene_id 必须为非空字符串")
  return [("characters", v) for v in cast] + ([("scenes", scene)] if scene else [])


def _resolve_asset(root: Path, assets: dict, collection: str, asset_id: str) -> list[Path]:
  item = assets.get(collection, {}).get(asset_id)
  if not isinstance(item, dict):
    raise ValueError(f"未知资产 {collection}.{asset_id}")
  refs = item.get("references")
  if not isinstance(refs, list):
    raise ValueError(f"{collection}.{asset_id}.references 必须是列表")
  result = []
  for ref in refs:
    if isinstance(ref, str):
      raw, approved = ref, item.get("approved") is True
    elif isinstance(ref, dict):
      raw, approved = ref.get("path"), ref.get("approved", item.get("approved")) is True
    else:
      raise ValueError(f"{collection}.{asset_id} 包含无效参考图")
    if not approved:
      continue
    if not isinstance(raw, str) or not raw.strip():
      raise ValueError(f"{collection}.{asset_id} 已批准参考图缺少 path")
    path = _inside(root, raw)
    if path.suffix.lower() not in _IMAGE_SUFFIXES or not path.is_file() or path.stat().st_size == 0:
      raise ValueError(f"{collection}.{asset_id} 已批准参考图不存在、为空或格式不支持：{raw}")
    _check_pin(ref, path)
    result.append(path)
  if not result:
    raise ValueError(f"{collection}.{asset_id} 尚无已批准且存在的参考图")
  return result


def resolve_shot_references(project: dict, shot: dict, project_root: str | Path,
                            *, strict: bool = True) -> list[Path]:
  """Return unique approved reference paths, ordered by shot cast then scene.

  An approval is explicit: per-reference approved:true, or a reference inherits
  the asset's approved:true. Unapproved images never enter the render pipeline.
  With strict=False, omit invalid/unknown assets (use continuity_report to see why).
  """
  root = Path(project_root).resolve()
  assets = _assets(project)
  resolved = []
  for collection, asset_id in _shot_asset_ids(shot):
    try:
      paths = _resolve_asset(root, assets, collection, asset_id)
    except ValueError:
      if strict:
        raise
      continue
    for path in paths:
      if path not in resolved:
        resolved.append(path)
  return resolved


def _describe_assets(root: Path, assets: dict) -> dict:
  """Small review-friendly asset card summaries; never expose external paths."""
  result = {}
  for collection in ("characters", "scenes"):
    result[collection] = {}
    for asset_id, item in assets.get(collection, {}).items():
      if not isinstance(item, dict):
        result[collection][asset_id] = {"references": [], "invalid": True}
        continue
      card = {key: str(item[key]) for key in ("name", "description", "role", "outfit")
              if isinstance(item.get(key), str)}
      refs = item.get("references")
      descriptions = []
      if isinstance(refs, list):
        for ref in refs:
          if isinstance(ref, str):
            raw, approved, meta = ref, item.get("approved") is True, {}
          elif isinstance(ref, dict):
            raw, approved = ref.get("path"), ref.get("approved", item.get("approved")) is True
            meta = {key: ref[key] for key in ("label", "description", "view", "pose", "outfit")
                    if isinstance(ref.get(key), str)}
          else:
            descriptions.append({"approved": False, "available": False, "invalid": True})
            continue
          try:
            if not isinstance(raw, str) or not raw.strip():
              raise ValueError("missing path")
            path = _inside(root, raw)
            normalized = path.relative_to(root).as_posix()
            available = (path.suffix.lower() in _IMAGE_SUFFIXES and path.is_file()
                         and path.stat().st_size > 0)
            if available and approved:
              _check_pin(ref, path)
          except (ValueError, OSError):
            normalized, available = None, False
          descriptions.append({"path": normalized, "approved": approved, "available": available, **meta})
      card["references"] = descriptions
      result[collection][asset_id] = card
  return result


def continuity_report(project: dict, project_root: str | Path) -> dict:
  """Report asset completeness and explicitly declared shot continuity groups.

  No subjective quality predictions. Scene/cast changes across a named group are
  warnings, not failures. A deliberate cut uses continuity_reset:true.
  """
  root = Path(project_root).resolve()
  shots = _ordered_shots(project)
  assets = _assets(project)
  issues = []
  details = []
  groups = {}

  def add(severity, code, message, sid=None):
    issues.append({"severity": severity, "code": code, "shot_id": sid, "message": message})

  if [s["shot_id"] for s in project["shots"]] != [s["shot_id"] for s in shots]:
    add("warning", "shot_order", "镜头按 shot_id 排序，原列表顺序与播放顺序不一致")
  previous_sid = None
  for shot in shots:
    sid = shot["shot_id"]
    if previous_sid is not None and sid != previous_sid + 1:
      add("warning", "shot_gap", "镜号不连续（允许保留历史镜号）", sid)
    previous_sid = sid
    if "duration" in shot:
      try:
        _duration(shot["duration"])
      except ValueError as exc:
        add("error", "duration", str(exc), sid)
    try:
      ids = _shot_asset_ids(shot)
    except ValueError as exc:
      add("error", "asset_id", str(exc), sid)
      ids = []
    cast = [v for kind, v in ids if kind == "characters"]
    scenes = [v for kind, v in ids if kind == "scenes"]
    scene = scenes[0] if scenes else None
    if assets.get("characters") and "cast" not in shot and not shot.get("no_anchor"):
      add("warning", "cast_missing", "存在角色资产，但该镜未显式声明 cast", sid)
    if assets.get("scenes") and scene is None:
      add("warning", "scene_missing", "存在场景资产，但该镜未显式声明 scene_id", sid)
    paths = []
    for collection, asset_id in ids:
      try:
        refs = _resolve_asset(root, assets, collection, asset_id)
        for path in refs:
          rel = path.relative_to(root).as_posix()
          if rel not in paths:
            paths.append(rel)
      except (OSError, ValueError) as exc:
        add("error", "reference_unavailable", str(exc), sid)
    if len(paths) > 3:
      add("error", "reference_limit", "每镜最多 3 张不同的角色/场景参考图", sid)
    group = shot.get("continuity_group")
    if group is not None:
      if not isinstance(group, str) or not group.strip():
        add("error", "continuity_group", "continuity_group 必须为非空字符串", sid)
      else:
        previous = groups.get(group)
        if "continuity_reset" in shot and not isinstance(shot["continuity_reset"], bool):
          add("error", "continuity_reset", "continuity_reset 必须为布尔值", sid)
        if previous and shot.get("continuity_reset") is not True:
          if previous["scene_id"] != scene:
            add("warning", "scene_change", f"连续性组 {group} 场景由镜 {previous['shot_id']} 改变", sid)
          if set(previous["cast"]) != set(cast):
            add("warning", "cast_change", f"连续性组 {group} 角色由镜 {previous['shot_id']} 改变", sid)
        groups[group] = {"shot_id": sid, "scene_id": scene, "cast": cast}
    details.append({"shot_id": sid, "cast": cast, "scene_id": scene, "references": paths})
  # Report broken definitions even when they are not currently referenced.
  referenced = {(kind, asset_id) for shot in shots for kind, asset_id in _safe_asset_ids(shot)}
  for collection in ("characters", "scenes"):
    for asset_id in assets.get(collection, {}):
      if (collection, asset_id) not in referenced:
        try:
          _resolve_asset(root, assets, collection, asset_id)
        except ValueError as exc:
          add("warning", "unused_reference_unavailable", str(exc))
  return {
      "ok": not any(v["severity"] == "error" for v in issues),
      "issues": issues,
      "shots": details,
      "definitions": {key: list(assets.get(key, {})) for key in ("characters", "scenes")},
      "asset_definitions": _describe_assets(root, assets),
  }


def _safe_asset_ids(shot):
  try:
    return _shot_asset_ids(shot)
  except ValueError:
    return []


def _hash_file(path: Path) -> str:
  with path.open("rb") as fh:
    digest = hashlib.sha256()
    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
      digest.update(chunk)
  return digest.hexdigest()
