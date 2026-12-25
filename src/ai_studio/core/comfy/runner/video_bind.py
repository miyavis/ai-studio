"""Bind the selected shot to the Director graph and sampling options."""

import json
from ai_studio.core.comfy import client as comfy
from . import video_graph
from ai_studio.core.comfy.h3_grid import H3_MAX_FRAMES
from ai_studio.core.comfy.template import find_nodes, set_params


def bind_shot(base_wf, plan, *, video_mode, sid, label, task_type, reference_audio_path, identity_name, identity_path):
  """Upload this already-approved shot and bind its source frames and timing."""
  fl2va = video_mode == "fl2va"
  pika_ref2va = video_mode == "pika_ref2va"
  prompt, seed = plan.prompt, plan.seed
  wf = json.loads(json.dumps(base_wf))
  if plan.visual_only:
    from .mv_endpoints import validate_visual_graph
    validate_visual_graph(wf, comfy.FPS)
    if not plan.frame_proof:
      raise ValueError("MV FL2VA 缺少首尾帧内容审核证明")
    uploaded_img_name,uploaded_tail_name = plan.frame_proof.upload(comfy.upload_image)
  else:
    uploaded_img_name = comfy.upload_image(plan.opening) if plan.opening.exists() else None
    uploaded_tail_name = comfy.upload_image(plan.tail) if fl2va else None
  if plan.identity_reference and identity_name is None and identity_path:
    identity_name = comfy.upload_image(identity_path)
  if plan.requested_frames > H3_MAX_FRAMES:
    print(
        f"  [提示] 第 {sid:03d} 镜请求 {plan.duration:.2f}s（{plan.requested_frames} 帧），"
        f"超过 H3 训练上限 15s / {H3_MAX_FRAMES} 帧，已按上限渲染；请拆镜或缩短旁白。"
    )
  if fl2va:
    converted = video_graph._apply_fl2va_frames(
        wf, uploaded_img_name or "", uploaded_tail_name or "", prompt,
        plan.effective_duration, task_type,
    )
    if not converted:
      raise RuntimeError("H3 FL2VA 改造失败：工作流需包含首尾帧 LoadImage 与 i2v 组节点")
  elif pika_ref2va:
    uploaded_voice = None
    if plan.audio_source is not None:
      if plan.audio_source == reference_audio_path:
        audio_excerpt = video_graph._slice_pika_audio_reference(
            plan.audio_source, plan.audio_offset, plan.effective_duration
        )
        try:
          uploaded_voice = comfy.upload_audio(audio_excerpt)
        finally:
          audio_excerpt.unlink(missing_ok=True)
      else:
        uploaded_voice = comfy.upload_audio(plan.audio_source)
    converted = video_graph._apply_pika_ref2va(
        wf, uploaded_img_name or "", uploaded_voice, prompt,
        plan.frames, round(plan.frames / comfy.FPS, 3),
        task_type, sid,
        identity_image_name=(identity_name if plan.identity_reference else None),
    )
    if not converted:
      raise RuntimeError("Pika Ref2VA 工作流改造失败：需包含 MiniMaxH3Director 与时间线段模板")
  refine_ids = [k for k, _ in find_nodes(wf, "director_refine")]
  if plan.refine:
    for k in refine_ids:
      wf[k].setdefault("inputs", {})["passes"] = int(comfy.REFINE_CFG.get("passes") or 1)
      sig_link = wf[k]["inputs"].get("sigmas")
      if isinstance(sig_link, list) and str(sig_link[0]) in wf:
        sched_inp = wf[str(sig_link[0])].setdefault("inputs", {})
        if "steps" in comfy.REFINE_CFG:
          sched_inp["steps"] = int(comfy.REFINE_CFG["steps"])
        if "denoise" in comfy.REFINE_CFG:
          sched_inp["denoise"] = float(comfy.REFINE_CFG["denoise"])
  else:
    for k in refine_ids:
      wf.pop(k, None)
    for v in wf.values():
      for key, val in list(v.get("inputs", {}).items()):
        if isinstance(val, list) and len(val) == 2 and str(val[0]) in refine_ids:
          v["inputs"].pop(key, None)
    for _k, v in find_nodes(wf, "director"):
      v.get("inputs", {}).pop("clear_vram_before_refine", None)

  wf_steps = 2
  for _k, n in find_nodes(wf, "director"):
    try:
      wf_steps = int(n.get("inputs", {}).get("steps", wf_steps))
    except (TypeError, ValueError):
      pass
  for _k, n in find_nodes(wf, "scheduler"):
    if not pika_ref2va:
      wf_steps = int(n.get("inputs", {}).get("steps", wf_steps))

  if uploaded_img_name and not fl2va:
    for _k, node in find_nodes(wf, "load_image"):
      node.setdefault("inputs", {})["image"] = uploaded_img_name
  for _k, node in find_nodes(wf, "director"):
    inputs = node.setdefault("inputs", {})
    set_params(node, "seed", seed)
    if "control_after_generate" in inputs:
      inputs["control_after_generate"] = "fixed"
    set_params(node, "steps", wf_steps)
    inputs["cfg"] = 1.0
    set_params(node, "frames", plan.frames)
    if isinstance(inputs.get("timeline_data"), str):
      try:
        tl = json.loads(inputs["timeline_data"])
        tl["totalFrames"] = plan.frames
        tl["durationSec"] = round(plan.frames / comfy.FPS, 3)
        inputs["timeline_data"] = json.dumps(tl)
      except Exception:
        pass
    if not pika_ref2va:
      set_params(node, "prompt", prompt)
  for _k, node in find_nodes(wf, "i2v_group"):
    set_params(node, "prompt", prompt)
    set_params(node, "duration", round(plan.frames / comfy.FPS, 3))

  tag = (
      f"{plan.duration:.2f}s | 渲染 {plan.frames} 帧"
      + (
          " | MV 首尾帧过渡（纯画面）" if plan.visual_only
          else " | fl2va 首尾帧过渡（画内对白由 H3 原生生成）" if fl2va
          else " | Pika Ref2VA 参考图 + 音频口型参考" if pika_ref2va and (plan.audio_source is not None)
          else " | Pika Ref2VA 参考图生成" if pika_ref2va
          else " | i2v 首帧直出"
      )
      + (
          f" | latent_upscale 精修（{plan.refine_scope}）" if plan.refine
          else " | LCM 6步直出" if pika_ref2va
          else " | 2步极速直出"
      )
  )
  if plan.visual_only:
    validate_visual_graph(wf, comfy.FPS)
  print(f"  已准备第 {sid:03d} 镜{label}工作流 [{tag}]")
  return wf, identity_name
