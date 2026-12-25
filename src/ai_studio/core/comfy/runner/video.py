"""Batch orchestration, quality gating and result collection for H3 shots."""

import json
from pathlib import Path
from ai_studio.core.comfy import client as comfy
from ai_studio.core.director.dialogue import require_legacy_dialogue_safe
from . import common
from . import video_graph
from .video_plan import plan_shot
from .video_bind import bind_shot
from .mv_endpoints import MVGraphSnapshot, MVWorkflowChanged, prepare_mv_graph, validate_visual_graph
from .mv_visual_output import verify_silent_clip, verified_visual_output
from .mv_frame_inputs import MVFrameProof, MVFrameChanged
from ai_studio.core.cache import render as render_cache
from ai_studio.core.prompts.h3 import resolve_voice_mode
from ai_studio.core.cache.render import file_signature, fingerprint, record, stable_seed, workflow_signature
from ai_studio.core.comfy.template import find_nodes, set_params
from .common import FORCE_SHOTS, TASK_TIMEOUT_SEC
from .image_plan import _is_anchor_shot


def render_h3_videos(
    wf_path: Path,
    shots: list,
    keyframes_dir: Path,
    out_dir: Path,
    durations: list = None,
    label: str = "视频",
    project: dict = None,
    video_mode: str = "i2va",
    reference_audio_path: Path | None = None,
    reference_audio_offset: float = 0.0,
    reference_audio_relation: str | dict = "reference",
    preflighted_workflow: MVGraphSnapshot | None = None,
    mv_soundtrack_signature: str = "",
    mv_frame_proofs: dict[int,MVFrameProof] | None = None,
):
  require_legacy_dialogue_safe(shots)
  from ai_studio.core.asset_tasks.gate import require_legacy_asset_tasks_safe
  require_legacy_asset_tasks_safe(project)
  video_mode = str(video_mode).lower()
  if video_mode not in ("i2va", "fl2va", "pika_ref2va"):
    raise ValueError(f"不支持的 H3 视频模式：{video_mode}")
  visual_mv = video_mode == "fl2va" and (project or {}).get("mv_frame_mode") == "fl2va"
  proofs = mv_frame_proofs if visual_mv and mv_frame_proofs is not None else {}

  def require_current(sid=None):
    if visual_mv:
      snapshot.require_current(wf_path)
      if sid in proofs:
        proofs[sid].require_current()

  if visual_mv:
    snapshot = preflighted_workflow if preflighted_workflow is not None else prepare_mv_graph(wf_path)
    if not isinstance(snapshot, MVGraphSnapshot):
      raise ValueError("MV FL2VA 需要冻结的工作流预检快照")
    require_current()
    wf_sig = snapshot.signature
    base_wf = snapshot.graph()
    fl2v_task_type = next(n["inputs"]["task_type"] for n in base_wf.values()
                          if n["class_type"] == "MiniMaxH3Director")
  else:
    base_wf = comfy.load_json_tolerant(wf_path)
    fl2v_task_type = video_graph._h3_fl2v_task_type() if video_mode == "fl2va" else ""
    wf_sig = workflow_signature(wf_path)
  pika_task_type, pika_preflight_error = None, None
  refine_sig = fingerprint(json.dumps(comfy.REFINE_CFG, sort_keys=True, ensure_ascii=False))
  status, tasks, fingerprints = {}, [], {}
  from ai_studio.core.review.quality import CandidateStore, enabled as quality_enabled, wait_message, _valid_seed, context_id
  quality_store = CandidateStore(Path(keyframes_dir).parent) if quality_enabled(project) else None
  quality_jobs, quality_pending = {}, set()
  critical = {s["shot_id"] for s in shots if s.get("quality_critical") or s.get("is_climax")
              or resolve_voice_mode(project, s)[0] == "r2v"} if quality_store else set()
  audio_offsets, elapsed = [], max(0.0, float(reference_audio_offset))
  for idx, shot in enumerate(shots):
    audio_offsets.append(elapsed)
    elapsed += (
        float(durations[idx]) if durations and idx < len(durations)
        else float(shot.get("duration", 4))
    )
  reference_audio_path = Path(reference_audio_path) if reference_audio_path else None
  if reference_audio_path is not None and not reference_audio_path.is_file():
    raise FileNotFoundError(f"H3 音频参考不存在：{reference_audio_path}")

  proj = project or {}
  character_anchor = str(proj.get("character_anchor") or "").strip()
  character_ref_value = str(proj.get("character_ref_image") or "").strip()
  character_ref_path: Path | None = None
  if character_ref_value:
    character_ref_path = Path(character_ref_value)
    if not character_ref_path.is_absolute():
      if quality_store:
        from ai_studio.core.review.quality import _resolve_reference
        character_ref_path = _resolve_reference(quality_store.root, character_ref_path)
      else:
        character_ref_path = comfy.BASE_DIR / character_ref_path
  elif character_anchor:
    character_ref_path = keyframes_dir.parent / "character_ref.png"

  identity_image_name: str | None = None
  identity_image_sig = ""
  if video_mode == "pika_ref2va" and character_ref_path and character_ref_path.is_file():
    has_anchor_shots = any(
        _is_anchor_shot(shot, character_anchor) if character_anchor
        else ("cast" not in shot and not bool(shot.get("no_anchor")))
        for shot in shots
    )
    if has_anchor_shots:
      identity_image_sig = file_signature(character_ref_path)

  # Keep original indices for durations/audio offsets. Review the critical group
  # before any ordinary-shot preprocessing, media uploads or queue submissions.
  ordered = list(enumerate(shots))
  if quality_store:
    ordered.sort(key=lambda item: item[1]["shot_id"] not in critical)
  for idx, shot in ordered:
    sid = shot["shot_id"]
    if quality_store and sid not in critical and (quality_pending.intersection(critical)
            or any(status.get(c) == "failed" for c in critical)):
      continue
    dur = (
        float(durations[idx])
        if durations and idx < len(durations)
        else float(shot.get("duration", 4))
    )
    dst = out_dir / f"shot_{sid:03d}.mp4"
    try:
      require_current(sid)
      plan = plan_shot(shot, project=project, dur=dur, video_mode=video_mode,
                       keyframes_dir=keyframes_dir, out_dir=out_dir, quality_store=quality_store,
                       character_anchor=character_anchor, character_ref_path=character_ref_path,
                       identity_image_sig=identity_image_sig, wf_sig=wf_sig, refine_sig=refine_sig,
                       reference_audio_path=reference_audio_path, reference_audio_relation=reference_audio_relation,
                       shot_audio_offset=audio_offsets[idx],
                       **({"mv_soundtrack_signature":mv_soundtrack_signature,
                           "mv_frame_proof":proofs.get(sid)} if visual_mv else {}))
      if visual_mv:
        proofs[sid] = plan.frame_proof
      require_current(sid)
      fp, quality_params = plan.fingerprint, plan.quality
      quality_plans = []
      if quality_store:
        raw_seed = (shot.get("quality_seeds") or {}).get("video")
        base_seed = _valid_seed(raw_seed) if raw_seed is not None else stable_seed("quality-video", sid)
        row, quality_plans = quality_store.plan("video", sid, context_id(fp, base_seed), base_seed)
        require_current(sid)
        if row:
          if visual_mv:
            verify_silent_clip(row["path"])
            require_current(sid)
          quality_store.promote(row, dst, out_dir / "review" / "videos" / f"{sid:03d}.ok")
          status[sid] = "skipped"
          continue
        quality_pending.add(sid)
        if not quality_plans:
          status[sid] = "pending"
          continue
      elif render_cache.is_fresh(out_dir, f"video_{sid}", fp, dst, force=sid in FORCE_SHOTS):
        if visual_mv:
          verify_silent_clip(dst)
        require_current(sid)
        print(f"  -> 第 {sid:03d} 镜{label}已存在且输入未变，自动跳过（支持单镜删除重做）。")
        status[sid] = "skipped"
        continue

      if video_mode == "pika_ref2va":
        if pika_task_type is None and pika_preflight_error is None:
          try:
            pika_task_type = video_graph.pika_task_type(base_wf)
          except Exception as exc:
            pika_preflight_error = str(exc)
        if pika_task_type is None:
          raise RuntimeError(pika_preflight_error or "Pika 预检：没有可用的 r2v 任务")
      require_current(sid)
      wf, identity_image_name = bind_shot(
          base_wf, plan, video_mode=video_mode, sid=sid, label=label,
          task_type=pika_task_type if video_mode == "pika_ref2va" else fl2v_task_type,
          reference_audio_path=reference_audio_path,
          identity_name=identity_image_name, identity_path=character_ref_path)
      require_current(sid)
      if quality_store:
        import time
        for spec in quality_plans:
          variant = json.loads(json.dumps(wf))
          for _k, node in find_nodes(variant, "director"):
            set_params(node, "seed", spec["seed"])
          key = f"video-{sid}-{spec['attempt']}-{spec['slot']}"
          comfy.set_output_prefix(variant, f"quality/{key}_{time.time_ns()}_")
          tasks.append((key, variant, dst))
          quality_jobs[key] = (sid, spec, quality_params)
      else:
        comfy.set_output_prefix(wf, f"video/{sid:03d}_")
        tasks.append((sid, wf, dst))
        fingerprints[sid] = fp
    except (MVWorkflowChanged,MVFrameChanged):
      raise
    except Exception as exc:
      status[sid] = "failed"
      print(f"  [失败] 第 {sid:03d} 镜{label}工作流准备失败：{exc}")

  require_current()
  _collect(tasks, status, fingerprints, quality_jobs, quality_store, label, out_dir, require_current, visual_mv=visual_mv)
  require_current()
  for shot in shots:
    require_current(shot["shot_id"])
  if quality_store and quality_pending and "failed" not in status.values():
    raise wait_message("video", quality_pending.intersection(critical) or quality_pending)
  return status

def _collect(tasks, status, fingerprints, quality_jobs, quality_store, label, out_dir,
             require_current=lambda sid=None: None, *, visual_mv=False):
  from ai_studio.core.review.quality import save_history
  if tasks:
    print(f"\n================ 批量渲染 {len(tasks)} 段{label} ================")
    submissions = {}
    for batch in comfy.batched(tasks):
      if visual_mv:
        for key, wf, _dst in batch:
          validate_visual_graph(wf, comfy.FPS)
          require_current(quality_jobs[key][0] if quality_store else key)
      require_current()
      submissions.update(comfy.queue_prompts([(sid, wf) for sid, wf, _ in batch]))
    results = comfy.wait_for_all(submissions, timeout_sec=TASK_TIMEOUT_SEC)
    for key, _wf, dst in tasks:
      require_current(quality_jobs[key][0] if quality_store else key)
      result = results.get(key) or {}
      if visual_mv:
        sid = quality_jobs[key][0] if quality_store else key
        try:
          if result.get("status") != "success":
            raise RuntimeError(result.get("error") or "无有效渲染结果")
          with verified_visual_output(result.get("history") or {}, comfy.output_dir(), out_dir) as staged:
            require_current(sid)
            if quality_store:
              _sid, spec, params = quality_jobs[key]
              quality_store.save("video",sid,spec,staged,params)
              if status.get(sid) != "failed":
                status[sid] = "pending"
            else:
              staged.replace(dst)
              record(out_dir, f"video_{sid}", fingerprints[sid])
              status[sid] = "success"
        except (MVWorkflowChanged,MVFrameChanged):
          raise
        except Exception as exc:
          status[sid] = "failed"
          print(f"  [失败] 第 {sid:03d} 镜视觉结果：{exc}")
        continue
      if quality_store:
        sid, spec, params = quality_jobs[key]
        try:
          rows = save_history(quality_store, "video", sid, spec,
                              result.get("history") or {}, comfy.output_dir(), params) if result.get("status") == "success" else []
          if not rows:
            raise RuntimeError(result.get("error") or "无有效候选视频")
          if status.get(sid) != "failed":
            status[sid] = "pending"
        except Exception as exc:
          status[sid] = "failed"
          print(f"  [失败] 第 {sid:03d} 镜视频候选：{exc}")
        continue
      sid = key
      if result.get("status") == "success" and common._copy_videos(result.get("history") or {}, dst):
        status[sid] = "success"
        record(out_dir, f"video_{sid}", fingerprints[sid])
        print(f"    已保存视频: {dst}")
      else:
        status[sid] = "failed"
        print(
            f"  [失败] 第 {sid:03d} 镜{label}渲染失败：{result.get('error') or '未捕获到视频输出，请检查工作流末尾保存节点'}"
        )
