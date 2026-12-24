"""Offline storyboard/animatic and explicit reference-asset contracts.

This module never contacts a renderer, fetches media, or synthesizes audio.
An optional audio track is an explicitly supplied, already-existing local file.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
_AUDIO_SUFFIXES = frozenset({".wav", ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".webm"})
DEFAULT_OUTPUT = Path("output") / "storyboard"
FORMAL_OUTPUT = Path("output") / "review" / "storyboards"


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


def visual_review_key(project: dict, shot: dict, stage: str) -> str:
  """Bind a recorded image to its visual brief without queuing or planning jobs."""
  from .quality import context_id, preview_settings
  assets = _assets(project)
  selected_assets = []
  for collection, asset_id in _shot_asset_ids(shot):
    item = assets.get(collection, {}).get(asset_id)
    if not isinstance(item, dict):
      raise ValueError(f"未知资产 {collection}.{asset_id}")
    selected_assets.append([collection, asset_id, *(item.get(k) for k in ("name", "description", "outfit"))])
  effective_anchor = "" if "cast" in shot else project.get("character_anchor")
  seed = (shot.get("quality_seeds") or {}).get(stage)
  # Maintain approval compatibility for legacy projects without a cast;
  # all explicit-cast briefs use the new identity-selection semantics.
  version = "visual-brief-v2-explicit-cast" if "cast" in shot else "visual-brief-v1"
  return context_id(version, stage, shot["shot_id"], shot.get("keyframe_t2i_prompt"),
                    shot.get("negative_prompt") or project.get("negative_prompt"), project.get("style_suffix"),
                    effective_anchor, shot.get("no_anchor"), selected_assets, seed,
                    preview_settings(project) if stage == "preview" else None)


def _verify_brief(project, shot, stage, root, store, row, preview):
  from .quality import _resolve_reference, _shot_refs
  params = row.get("params") or {}
  if "shot" not in params and "visual_review_key" not in params:
    return  # Explicit standalone imports do not claim a generated visual brief.
  if params.get("visual_review_key") != visual_review_key(project, shot, stage):
    raise ValueError("提示词、资产或预览配置已变化，需要重新审核")
  needs_anchor = bool(project.get("character_ref_image") or str(project.get("character_anchor") or "").strip())
  anchor = (_resolve_reference(root, project.get("character_ref_image")) or root / "character_ref.png"
            ) if needs_anchor else None
  refs = _shot_refs(project, shot, root, anchor)
  if anchor and anchor.resolve() in refs and not store.reference_approved(anchor):
    raise ValueError("定妆图审批已失效")
  if stage == "image":
    if not preview:
      raise ValueError("依赖的已选预览已失效")
    refs = list(dict.fromkeys([Path(preview["path"]).resolve(), *refs]))
  # Read only currently authorized sources, never an arbitrary path from metadata.
  current = [{"path": str(path), "sha256": _hash_file(path)} for path in refs]
  if params.get("refs") != current:
    raise ValueError("参考图或构图预览已变化，需要重新审核")


def _selected_frame(project, root, shot):
  """Use only reviewed current assets when the quality workflow is enabled."""
  from .quality import CandidateStore, enabled

  sid = shot["shot_id"]
  frame = _inside(root, f"keyframes/{sid:03d}.png")
  existing = frame.is_file() and frame.stat().st_size > 0
  if not enabled(project):
    return (frame if existing else None), ("canonical" if existing else "missing"), [], None

  store = CandidateStore(root)
  issues = []
  preview = None
  for stage in ("preview", "image"):
    try:
      row = store.selected(stage, sid)
      if not row:
        continue
      selected = Path(row["path"]).resolve()
      if not selected.is_relative_to(root):
        raise ValueError("候选路径超出工程")
      if selected.suffix.lower() not in _IMAGE_SUFFIXES or _hash_file(selected) != row["sha256"]:
        raise ValueError("候选格式或内容校验失败")
      try:
        _verify_brief(project, shot, stage, root, store, row, preview)
      except (OSError, ValueError, KeyError, TypeError, AttributeError):
        issues.append({"severity": "warning", "code": "visual_brief_changed", "shot_id": sid,
                       "message": f"{stage} 的提示、参考图或审批已变化；请重新生成并选择当前候选"})
        continue
      if stage == "image":
        if existing and _hash_file(frame) == row["sha256"]:
          return frame, "canonical", issues, row["sha256"]
        issues.append({"severity": "warning", "code": "canonical_not_current", "shot_id": sid,
                       "message": "正式首帧缺失或不匹配当前已选版本，仅使用已选预览图"})
      else:
        preview = row
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
      issues.append({"severity": "warning", "code": "selection_invalid", "shot_id": sid,
                     "message": f"{stage} 候选选择无效：{type(exc).__name__}"})
  if preview:
    return Path(preview["path"]).resolve(), "preview", issues, preview["sha256"]
  return None, "missing", issues, None


def build_timeline(project: dict, project_root: str | Path, durations=None) -> dict:
  """Create a source-relative timeline sorted by shot_id, without side effects.

  Optional durations is a sequence matching sorted shots or a shot_id mapping.
  Missing images are represented as null and flagged in the report.
  """
  root = Path(project_root).resolve()
  shots = _ordered_shots(project)
  if durations is not None and not isinstance(durations, (dict, list, tuple)):
    raise ValueError("时长覆盖必须是列表或镜号映射")
  if isinstance(durations, (list, tuple)) and len(durations) != len(shots):
    raise ValueError("实际镜长条数与分镜不一致")
  if isinstance(durations, dict):
    if len(durations) != len(shots) or set(map(str, durations)) != {str(s["shot_id"]) for s in shots}:
      raise ValueError("实际镜长镜号与分镜不一致")
  report = continuity_report(project, root)
  by_sid = {v["shot_id"]: v for v in report["shots"]}
  items = []
  elapsed = 0.0
  for index, shot in enumerate(shots):
    sid = shot["shot_id"]
    value = (shot.get("duration") if durations is None else durations[index]
             if not isinstance(durations, dict) else durations.get(str(sid), durations.get(sid)))
    if durations is None and "duration" not in shot:
      raise ValueError(f"第 {sid} 镜未设置 duration；请提供实际镜长文件或指定 --timing")
    duration = _duration(value)
    end = elapsed + duration
    if not math.isfinite(end):
      raise ValueError("累积镜长过大")
    frame, frame_source, issues, approved_hash = _selected_frame(project, root, shot)
    report["issues"].extend(issues)
    image = frame.relative_to(root).as_posix() if frame else None
    if image is None:
      report["issues"].append({"severity": "warning", "code": "frame_missing", "shot_id": sid,
                               "message": f"未找到可预览首帧 {sid:03d}.png"})
    meta = by_sid[sid]
    items.append({
        "shot_id": sid, "start": round(elapsed, 6), "end": round(end, 6), "duration": duration,
        "image": image, "frame_source": frame_source, "cast": meta["cast"], "scene_id": meta["scene_id"],
        "references": meta["references"],
        **({"approved_image_sha256": approved_hash} if approved_hash else {}),
        "action": str(shot.get("h3_motion_prompt") or ""),
        "narration": str(shot.get("narration") or ""),
    })
    elapsed = end
  return {"title": str(project.get("title") or "Storyboard"), "total_duration": round(elapsed, 6),
          "shots": items, "continuity": report, "audio": None}


def _copy_asset(source: Path, directory: Path, approved_hash=None) -> str:
  digest = _hash_file(source)
  if approved_hash and approved_hash != digest:
    raise ValueError("复制前已选素材已变化，请重新审核")
  name = digest + source.suffix.lower()
  dest = directory / name
  # Content-addressed immutable assets; never overwrite an existing differing file.
  if dest.is_symlink():
    raise ValueError(f"拒绝写入符号链接：{dest.name}")
  if dest.exists():
    if not dest.is_file() or _hash_file(dest) != digest:
      raise ValueError(f"已有预览资产内容冲突：{dest.name}")
  else:
    fd, temp_name = tempfile.mkstemp(prefix=".asset-", dir=directory)
    os.close(fd)
    temp = Path(temp_name)
    try:
      shutil.copyfile(source, temp)
      if _hash_file(temp) != digest:
        raise RuntimeError("复制期间源文件已变化，请重新导出预览")
      os.replace(temp, dest)
    finally:
      temp.unlink(missing_ok=True)
  return "assets/" + name


def _hash_file(path: Path) -> str:
  with path.open("rb") as fh:
    digest = hashlib.sha256()
    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
      digest.update(chunk)
  return digest.hexdigest()


def _write_text(path: Path, text: str):
  if path.is_symlink():
    raise ValueError(f"拒绝写入符号链接：{path.name}")
  fd, name = tempfile.mkstemp(prefix=".storyboard-", dir=path.parent)
  temp = Path(name)
  try:
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
      fh.write(text)
    os.replace(temp, path)
  finally:
    temp.unlink(missing_ok=True)


def export_storyboard(project: dict, project_root: str | Path, *, durations=None,
                      audio_path: str | Path | None = None,
                      output_dir: str | Path = DEFAULT_OUTPUT) -> dict:
  """Export HTML + JSON timeline/report; images are safe local copies.

  audio_path, if set, refers to caller-provided existing authorized audio.
  The audio is copied unchanged; no audio is fetched, generated, or modified.
  """
  root = Path(project_root).resolve()
  folder = _inside(root, output_dir)
  if folder.is_relative_to(_inside(root, FORMAL_OUTPUT)):
    raise ValueError("正式审核目录只用于不可变的分镜版本，请使用普通预演目录")
  if folder == root:
    raise ValueError("预览输出目录不得是工程根目录")
  timeline = build_timeline(project, root, durations)
  audio = None
  if audio_path is not None:
    path = Path(audio_path)
    # Explicit absolute paths are allowed for audio supplied by the caller.
    audio = path.resolve() if path.is_absolute() else _inside(root, path)
    if audio.suffix.lower() not in _AUDIO_SUFFIXES or not audio.is_file() or not audio.stat().st_size:
      raise ValueError("指定的已有音频不存在、为空或格式不支持")
    from core.media.utils import media_dur
    try:
      seconds = media_dur(audio)
    except (OSError, TimeoutError, RuntimeError):
      seconds = 0.0
    if math.isfinite(seconds) and seconds > 0:
      delta = round(seconds - timeline["total_duration"], 3)
      timeline["audio_timing"] = {"duration": round(seconds, 3), "difference": delta}
      if abs(seconds - timeline["total_duration"]) > 0.25:
        timeline["continuity"]["issues"].append({"severity": "warning", "code": "audio_timing_mismatch", "shot_id": None,
                                                 "message": f"已有音频与分镜总时长相差 {delta:.3f} 秒，请检查剪辑时间轴"})
    else:
      timeline["continuity"]["issues"].append({"severity": "warning", "code": "audio_duration_unknown", "shot_id": None,
                                               "message": "无法测得已有音频的时长，不能验证音画总时长"})

  folder.mkdir(parents=True, exist_ok=True)
  marker = folder / ".storyboard-export-v1"
  if marker.is_symlink():
    raise ValueError("拒绝使用符号链接预演标记")
  if not marker.exists():
    if any((folder / name).exists() or (folder / name).is_symlink()
           for name in ("index.html", "timeline.json", "continuity.json")):
      raise ValueError("输出目录已有非预演文件，请改用独立预览目录")
    _write_text(marker, "ai-studio storyboard export v1\n")
  elif not marker.is_file() or marker.read_text(encoding="utf-8") != "ai-studio storyboard export v1\n":
    raise ValueError("预演目录标记无效")
  asset_dir = folder / "assets"
  if asset_dir.is_symlink():
    raise ValueError("拒绝使用符号链接预览资产目录")
  asset_dir.mkdir(exist_ok=True)
  for shot in timeline["shots"]:
    if shot["image"]:
      shot["source_image"] = shot["image"]
      shot["image"] = _copy_asset(_inside(root, shot["image"]), asset_dir, shot.get("approved_image_sha256"))
  if audio is not None:
    timeline["audio"] = _copy_asset(audio, asset_dir)
  for name, content in _documents(timeline).items():
    _write_text(folder / name, content)
  return timeline


def _documents(timeline, review_id=None):
  # Canonical UTF-8 bytes let the CLI verify the same page the reviewer opens.
  encoded = json.dumps(timeline, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
  safe = encoded.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
  if review_id is None:
    banner = "草稿预演（仅供对照；不是正式审批页面）"
  else:
    banner = ("正式分镜审核版本：" + review_id +
              "<br>请在完整查看此版本后运行：<code>python -m cli.review_shots "
              "&lt;工程目录&gt; approve-storyboard " + review_id + "</code>")
  return {
      "timeline.json": encoded + "\n",
      "continuity.json": json.dumps(timeline["continuity"], ensure_ascii=False, indent=2,
                                    sort_keys=True, allow_nan=False) + "\n",
      "index.html": _HTML.replace("<!--__REVIEW__-->", banner, 1).replace("/*__TIMELINE__*/", safe, 1),
  }


def _text_hash(value):
  return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _serialize(value):
  return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass
class FormalStoryboard:
  """Expected contents calculated from the live production inputs, never from a saved page."""
  review_id: str
  folder: Path
  documents: dict
  sources: dict
  checksums: dict

  @property
  def record(self):
    return {"version": 2, "review_id": self.review_id, "manifest_sha256": self.checksums["manifest.json"]}

  def verify(self):
    # Do not read file names from on-disk metadata. Snapshot identity and every
    # expected byte (including the embedded player and assets) must match.
    if self.folder.is_symlink() or (self.folder / "assets").is_symlink():
      raise ValueError("正式分镜版本无效：审核文件不可使用符号链接")
    for name, expected in self.checksums.items():
      path = self.folder / name
      if path.is_symlink() or not path.is_file() or _hash_file(path) != expected:
        raise ValueError(f"正式分镜版本损坏或缺失（{name}）；请移走该版本目录后重新运行生产线")

  def publish(self):
    # Build privately, then atomically publish an immutable version. Other
    # reviewers never see a half-written HTML/timeline/image combination.
    if not self.folder.exists():
      parent = self.folder.parent
      parent.mkdir(parents=True, exist_ok=True)
      with tempfile.TemporaryDirectory(prefix=".stage-", dir=parent) as stage:
        # Rename a child, not the TemporaryDirectory itself (Windows cleanup).
        folder = Path(stage) / "snapshot"
        assets = folder / "assets"
        assets.mkdir(parents=True)
        for name, source in self.sources.items():
          actual = _copy_asset(source, assets, self.checksums[name])
          if actual != name:
            raise ValueError("正式分镜素材在导出时发生变化，请重新审核")
        for name, content in self.documents.items():
          _write_text(folder / name, content)
        try:
          folder.rename(self.folder)
        except OSError:
          # Another process may have published the identical revision.
          if not self.folder.is_dir():
            raise
    self.verify()


def prepare_formal_storyboard(project, root, durations=None):
  """Compute a review identity for the exact silent page, timing and selected assets."""
  root = Path(root).resolve()
  parent = _inside(root, FORMAL_OUTPUT)
  if parent != root / FORMAL_OUTPUT:
    raise ValueError("正式分镜目录不可使用符号链接")
  timeline = build_timeline(project, root, durations)
  if not timeline["continuity"]["ok"]:
    raise ValueError("分镜连续性校验存在错误")
  sources, checksums, refs = {}, {}, {}
  for shot in timeline["shots"]:
    path, expected = shot.get("image"), shot.get("approved_image_sha256")
    if not path or not expected:
      raise ValueError(f"第 {shot['shot_id']} 镜缺少已选分镜图")
    source = _inside(root, path)
    key = f"assets/{expected}{source.suffix.lower()}"
    sources[key], checksums[key] = source, expected
    shot["source_image"], shot["image"] = path, key
    for ref in shot["references"]:
      if ref not in refs:
        refs[ref] = _hash_file(_inside(root, ref))
  timeline["reference_sha256"] = refs
  # No self-reference: hash the page with a fixed placeholder first, then
  # render the hexadecimal ID into the actual human-facing title and command.
  version_input = {name: _text_hash(content) for name, content in
                   _documents(timeline, "REVIEW_ID").items()}
  review_id = _text_hash(_serialize(["formal-storyboard-v2", version_input, checksums]))
  docs = _documents(timeline, review_id)
  checksums.update({name: _text_hash(content) for name, content in docs.items()})
  docs["manifest.json"] = _serialize({"version": 2, "review_id": review_id,
                                      "files": checksums}) + "\n"
  checksums["manifest.json"] = _text_hash(docs["manifest.json"])
  return FormalStoryboard(review_id, parent / review_id, docs, sources, checksums)


_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Storyboard</title>
<style>
:root{color-scheme:dark;font-family:system-ui,sans-serif;background:#141820;color:#e9eef8}
body{max-width:1100px;margin:2rem auto;padding:0 1rem} h1{margin-bottom:.5rem}
#stage{height:min(54vh,520px);background:#252c39;display:grid;place-items:center;position:relative;border-radius:12px;overflow:hidden}
#stage img{width:100%;height:100%;object-fit:contain}#empty{position:absolute;color:#aab7c8}
.controls{display:flex;gap:.7rem;align-items:center;margin:1rem 0;flex-wrap:wrap}button{background:#344359;color:white;padding:.6rem 1rem;cursor:pointer;border:0;border-radius:6px}
input[type=range]{flex:1;min-width:150px}#timeline{display:grid;grid-template-columns:repeat(auto-fill,minmax(145px,1fr));gap:.6rem}
.shot{text-align:left;padding:.6rem;background:#253046;min-height:72px}.shot.active{outline:2px solid #7cd5b6}
.shot img{display:block;width:100%;height:85px;object-fit:contain}.minor{color:#abbad0;white-space:pre-wrap}
.error{color:#ffb4ad}
</style></head><body>
<p class="minor" style="overflow-wrap:anywhere"><!--__REVIEW__--></p>
<h1 id="title"></h1><p id="subtitle" class="minor"></p>
<div id="stage"><img id="frame" alt="" hidden><span id="empty">缺少首帧（本镜保留时长）</span></div>
<div class="controls"><button id="play" type="button">播放</button><input id="seek" type="range" min="0" step="0.01" value="0" aria-label="时间轴"><span id="clock"></span></div>
<div id="current"></div><p id="action" class="minor"></p><p id="audio-status" class="minor"></p>
<div id="timeline"></div><h2>连续性检查</h2><ul id="issues"></ul>
<script type="application/json" id="data">/*__TIMELINE__*/</script>
<script>
"use strict";
const data=JSON.parse(document.getElementById("data").textContent);
const el=id=>document.getElementById(id);
el("title").textContent=data.title;
el("subtitle").textContent=data.shots.length+" 镜 · "+data.total_duration.toFixed(2)+" 秒";
const range=el("seek"), frame=el("frame"), clock=el("clock"), play=el("play");
const audio=data.audio?new Audio(data.audio):null;
range.max=data.total_duration;
let t=0, running=false, start=0, stamp=0, active=-1, raf=0, mediaClock=false, generation=0;
const buttons=data.shots.map((s,index)=>{
  const b=document.createElement("button");
  b.className="shot"; b.type="button";
  if(s.image){const i=document.createElement("img");i.src=s.image;i.alt="";i.loading="lazy";b.appendChild(i);}
  b.appendChild(document.createTextNode("镜 "+s.shot_id+" · "+s.duration.toFixed(2)+"s"));
  b.addEventListener("click",()=>seek(s.start));el("timeline").appendChild(b);return b;
});
for(const issue of data.continuity.issues){
  const li=document.createElement("li");
  li.textContent=(issue.shot_id===null?"":("镜 "+issue.shot_id+": "))+issue.message;
  if(issue.severity==="error")li.className="error";el("issues").appendChild(li);
}
function draw(){
  range.value=t;clock.textContent=t.toFixed(2)+" / "+data.total_duration.toFixed(2)+"s";
  let i=data.shots.findIndex(s=>t<s.end);if(i<0)i=data.shots.length-1;
  if(i===active)return;active=i;const s=data.shots[i];
  if(s.image){frame.src=s.image;frame.hidden=false;el("empty").hidden=true;}
  else{frame.removeAttribute("src");frame.hidden=true;el("empty").hidden=false;}
  el("current").textContent="镜 "+s.shot_id+" · "+s.start.toFixed(2)+"–"+s.end.toFixed(2)+"s · "+(s.scene_id||"未声明场景")+" · "+(s.cast.join(", ")||"未声明角色");
  el("action").textContent=s.action;if(s.narration)el("action").appendChild(document.createTextNode("\n"+s.narration));
  buttons.forEach((b,j)=>b.classList.toggle("active",j===i));
}
function wallClock(now){mediaClock=false;start=t;stamp=now;}
function audioSeek(){
  if(audio&&audio.readyState>=1)audio.currentTime=Number.isFinite(audio.duration)?Math.min(t,audio.duration):t;
}
function startAudio(){
  if(!audio||audio.error)return;
  const token=++generation;
  audioSeek();
  if(Number.isFinite(audio.duration)&&t>=audio.duration){audio.pause();return;}
  mediaClock=true;
  audio.play().catch(()=>{
    if(!running||token!==generation)return;
    wallClock(performance.now());
    el("audio-status").textContent="音频无法在当前浏览器播放，静态预演继续。";
  });
}
function seek(v){
  t=Math.max(0,Math.min(data.total_duration,Number(v)));wallClock(performance.now());
  if(running&&t>=data.total_duration){stop();audioSeek();}
  else if(running)startAudio();else audioSeek();
  draw();
}
function stop(){running=false;mediaClock=false;++generation;cancelAnimationFrame(raf);if(audio)audio.pause();play.textContent="播放";}
function tick(now){if(!running)return;
  if(mediaClock){
    // Audio is the master clock. Paused decoding or buffering must not advance the cut.
    if(audio.readyState>=1&&!audio.seeking)t=Math.min(data.total_duration,audio.currentTime);
    if(audio.ended)wallClock(now);
  }else t=Math.min(data.total_duration,start+Math.max(0,now-stamp)/1000);
  draw();
  if(t>=data.total_duration){stop();return;}raf=requestAnimationFrame(tick);}
play.addEventListener("click",()=>{if(running){stop();return;}if(t>=data.total_duration)seek(0);
  running=true;wallClock(performance.now());play.textContent="暂停";startAudio();raf=requestAnimationFrame(tick);});
range.addEventListener("input",()=>seek(range.value));
if(audio){el("audio-status").textContent="使用明确指定的已有音轨；长度不足时仅继续画面。";
  audio.addEventListener("loadedmetadata",()=>{audioSeek();if(mediaClock&&Number.isFinite(audio.duration)&&t>=audio.duration){
    ++generation;audio.pause();wallClock(performance.now());}});
  audio.addEventListener("error",()=>{++generation;wallClock(performance.now());el("audio-status").textContent="音频不可播放，预演仍可使用。";});}
else el("audio-status").textContent="静音预演（未指定已有音频）";
draw();
</script></body></html>"""
