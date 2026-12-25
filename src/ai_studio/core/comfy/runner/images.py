"""Opening and end keyframe rendering."""

import shutil
from pathlib import Path
from ai_studio.core.comfy import client as comfy
from ai_studio.core.prompts.h3 import resolve_shot_cast, tailframe_prompt
from ai_studio.core.cache.render import file_signature, record, workflow_signature
from .common import TASK_TIMEOUT_SEC, _copy_images
from .image_plan import _build_single_keyframe_task, _norm_ws, _pick_bootstrap_anchor_sid


def render_keyframes(
    wf_path: Path,
    project: dict,
    shots: list,
    keyframes_dir: Path,
    mode: str = "mv",
):
  """Prepare all pending first-frame workflows, submit in batches, map by key.

  When `character_ref_image` is configured (or anchor is present) but the file
  does not exist yet, automatically renders the best anchor shot first and
  promotes it to `character_ref.png` so subsequent shots stay consistent.
  """
  from ai_studio.core.asset_tasks.gate import require_legacy_asset_tasks_safe
  require_legacy_asset_tasks_safe(project)
  from ai_studio.core.review.quality import enabled, render_frames
  if enabled(project):
    return render_frames(wf_path, project, shots, keyframes_dir, mode)
  if not wf_path.exists():
    print(f">>> 未检测到 {wf_path.name}，跳过首帧生成。")
    return {}
  label = "横屏 MV 首帧" if mode == "mv" else "竖屏首帧定妆图"
  base_wf = comfy.load_json_tolerant(wf_path)
  wf_sig = workflow_signature(wf_path)
  anchor = str(project.get("character_anchor") or "").strip()
  norm_anchor = _norm_ws(anchor)
  proj_style = str(project.get("style_suffix") or "").strip()
  proj_neg = str(project.get("negative_prompt") or "").strip()

  ref_uploaded = None
  ref_sig = ""
  ref_image = str(project.get("character_ref_image", "") or "").strip()
  ref_path: Path | None = None
  if ref_image:
    ref_path = Path(ref_image)
    if not ref_path.is_absolute():
      ref_path = comfy.BASE_DIR / ref_image
  elif anchor:
    ref_path = keyframes_dir.parent / "character_ref.png"

  status, tasks, fingerprints = {}, [], {}

  # 1. 若参考图尚不存在且存在主角镜头，自动先渲染 1 张基准定妆图并晋升为 character_ref.png
  if ref_path is not None and not ref_path.is_file() and anchor:
    boot_sid = _pick_bootstrap_anchor_sid(shots, anchor)
    if boot_sid is not None:
      boot_shot = next(s for s in shots if int(s["shot_id"]) == boot_sid)
      boot_dst = keyframes_dir / f"{boot_sid:03d}.png"
      if boot_dst.is_file():
        ref_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(boot_dst, ref_path)
        print(f"  -> 自动复用已有的第 {boot_sid:03d} 镜首帧作为角色定妆参考图：{ref_path.name}")
      else:
        print(f"  -> 未检测到 {ref_path.name}，优先渲染第 {boot_sid:03d} 镜作为全片定妆基准图...")
        st, boot_task, boot_fp = _build_single_keyframe_task(
            boot_shot,
            base_wf=base_wf,
            wf_sig=wf_sig,
            keyframes_dir=keyframes_dir,
            mode=mode,
            anchor=anchor,
            norm_anchor=norm_anchor,
            proj_style=proj_style,
            proj_neg=proj_neg,
            ref_uploaded=None,
            ref_sig="",
        )
        if st == "pending" and boot_task is not None:
          sub = comfy.queue_prompts([(boot_sid, boot_task[1])])
          res = comfy.wait_for_all(sub, timeout_sec=TASK_TIMEOUT_SEC).get(boot_sid) or {}
          if res.get("status") == "success" and _copy_images(res.get("history") or {}, boot_dst):
            status[boot_sid] = "success"
            if boot_fp:
              record(keyframes_dir, f"keyframe_{boot_sid}", boot_fp)
            ref_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(boot_dst, ref_path)
            print(f"    已生成并锁定全片定妆参考图: {ref_path.name}")
          else:
            status[boot_sid] = "failed"
            print(f"  [警告] 定妆基准镜 {boot_sid:03d} 生成失败，后续镜头退回纯文本锚点。")

  if ref_path is not None and ref_path.is_file() and any("cast" not in s for s in shots):
    ref_uploaded = comfy.upload_image(ref_path)
    ref_sig = file_signature(ref_path)
    print(f"  已加载角色参考图：{ref_path.name}")

  # 2. 构建其余所有镜头首帧任务
  for shot in shots:
    sid = shot["shot_id"]
    if sid in status:
      continue
    try:
      shot_ref_path = str(shot.get("visual_ref_image") or "").strip()
      shot_ref = Path(shot_ref_path) if shot_ref_path else None
      if shot_ref is not None and not shot_ref.is_absolute():
        shot_ref = comfy.BASE_DIR / shot_ref
      if shot_ref is not None and not shot_ref.is_file():
        raise FileNotFoundError(f"镜头专用参考图不存在：{shot_ref}")
      casting = resolve_shot_cast(project, shot)
      explicit_cast = casting.members is not None
      st, task_item, fp = _build_single_keyframe_task(
          shot,
          base_wf=base_wf,
          wf_sig=wf_sig,
          keyframes_dir=keyframes_dir,
          mode=mode,
          anchor="" if explicit_cast else anchor,
          norm_anchor="" if explicit_cast else norm_anchor,
          proj_style=proj_style,
          proj_neg=str(shot.get("negative_prompt") or proj_neg),
          ref_uploaded=None if explicit_cast else ref_uploaded,
          ref_sig="" if explicit_cast else ref_sig,
          prompt_override=(str(shot.get("keyframe_t2i_prompt") or "") + ". " +
                           casting.frame_clause()) if explicit_cast else None,
          reference_image_path=shot_ref,
      )
      if st == "skipped":
        print(f"  -> 第 {sid:03d} 镜首帧已存在且输入未变，自动跳过。")
        status[sid] = "skipped"
      elif task_item is not None and fp is not None:
        tasks.append(task_item)
        fingerprints[sid] = fp
        print(f"  已准备第 {sid:03d} 镜{label}工作流")
    except Exception as exc:
      status[sid] = "failed"
      print(f"  [失败] 第 {sid:03d} 镜{label}工作流准备失败：{exc}")

  if tasks:
    print(f"\n================ 批量绘制 {len(tasks)} 张{label} ================")
    submissions = {}
    for batch in comfy.batched(tasks):
      submissions.update(comfy.queue_prompts([(sid, wf) for sid, wf, _ in batch]))
    results = comfy.wait_for_all(submissions, timeout_sec=TASK_TIMEOUT_SEC)
    for sid, _wf, dst in tasks:
      result = results.get(sid) or {}
      if result.get("status") == "success" and _copy_images(result.get("history") or {}, dst):
        status[sid] = "success"
        record(keyframes_dir, f"keyframe_{sid}", fingerprints[sid])
        print(f"    已保存首帧: {dst}")
      else:
        status[sid] = "failed"
        print(f"  [失败] 第 {sid:03d} 镜{label}渲染失败：{result.get('error') or '未捕获到图像输出'}")
  comfy.free_vram()
  return status


def render_tailframes(
    wf_path: Path,
    project: dict,
    shots: list,
    keyframes_dir: Path,
    mode: str = "comic",
):
  """Render cached end frames, using each shot's opening image as the reference."""
  from ai_studio.core.asset_tasks.gate import require_legacy_asset_tasks_safe
  require_legacy_asset_tasks_safe(project)
  from ai_studio.core.review.quality import enabled, render_frames
  if enabled(project):
    return render_frames(wf_path, project, shots, keyframes_dir, mode, tail=True)
  if not wf_path.exists():
    print(f">>> 未检测到 {wf_path.name}，跳过尾帧生成。")
    return {int(s["shot_id"]): "failed" for s in shots}
  base_wf = comfy.load_json_tolerant(wf_path)
  wf_sig = workflow_signature(wf_path)
  anchor = str(project.get("character_anchor") or "").strip()
  proj_style = str(project.get("style_suffix") or "").strip()
  proj_neg = str(project.get("negative_prompt") or "").strip()
  status, tasks, fingerprints = {}, [], {}

  for shot in shots:
    sid = int(shot["shot_id"])
    first_frame = keyframes_dir / f"{sid:03d}.png"
    if not first_frame.is_file():
      status[sid] = "failed"
      print(f"  [失败] 第 {sid:03d} 镜缺少首帧，无法生成尾帧。")
      continue
    try:
      prompt = tailframe_prompt(shot, project)
      casting = resolve_shot_cast(project, shot)
      explicit_cast = casting.members is not None
      if not prompt:
        raise ValueError("缺少可用的尾帧提示词或动作终点")
      st, task_item, fp = _build_single_keyframe_task(
          shot,
          base_wf=base_wf,
          wf_sig=wf_sig,
          keyframes_dir=keyframes_dir,
          mode=mode,
          anchor="" if explicit_cast else anchor,
          norm_anchor="" if explicit_cast else _norm_ws(anchor),
          proj_style=proj_style,
          proj_neg=proj_neg,
          ref_uploaded=None,
          ref_sig=file_signature(first_frame),
          frame_kind="tail",
          prompt_override=prompt + ". " + casting.frame_clause() if explicit_cast else prompt,
          reference_image_path=first_frame,
      )
      if st == "skipped":
        print(f"  -> 第 {sid:03d} 镜尾帧已存在且输入未变，自动跳过。")
        status[sid] = "skipped"
      elif task_item is not None and fp is not None:
        tasks.append(task_item)
        fingerprints[sid] = fp
        print(f"  已准备第 {sid:03d} 镜 FL2VA 尾帧工作流")
    except Exception as exc:
      status[sid] = "failed"
      print(f"  [失败] 第 {sid:03d} 镜尾帧工作流准备失败：{exc}")

  if tasks:
    print(f"\n================ 批量绘制 {len(tasks)} 张 FL2VA 尾帧 ================")
    submissions = {}
    for batch in comfy.batched(tasks):
      submissions.update(comfy.queue_prompts([(sid, wf) for sid, wf, _ in batch]))
    results = comfy.wait_for_all(submissions, timeout_sec=TASK_TIMEOUT_SEC)
    for sid, _wf, dst in tasks:
      result = results.get(sid) or {}
      if result.get("status") == "success" and _copy_images(result.get("history") or {}, dst):
        status[sid] = "success"
        record(keyframes_dir, f"tailframe_{sid}", fingerprints[sid])
        print(f"    已保存尾帧: {dst}")
      else:
        status[sid] = "failed"
        print(f"  [失败] 第 {sid:03d} 镜尾帧渲染失败：{result.get('error') or '未捕获到图像输出'}")
  comfy.free_vram()
  return status
