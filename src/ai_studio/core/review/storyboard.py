"""Offline storyboard/animatic and explicit reference-asset contracts.

This module never contacts a renderer, fetches media, or synthesizes audio.
An optional audio track is an explicitly supplied, already-existing local file.
"""
from __future__ import annotations

import math
from pathlib import Path

from .storyboard_assets import (
    _IMAGE_SUFFIXES, _assets, _duration, _hash_file, _inside, _ordered_shots,
    _shot_asset_ids, continuity_report, resolve_shot_references,
)
from .storyboard_snapshot import (
    _HTML, FormalStoryboard, _copy_asset, _documents, _serialize, _text_hash, _write_text,
)


_AUDIO_SUFFIXES = frozenset({".wav", ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".webm"})
DEFAULT_OUTPUT = Path("output") / "storyboard"
FORMAL_OUTPUT = Path("output") / "review" / "storyboards"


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
    from ai_studio.core.media.utils import media_dur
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
