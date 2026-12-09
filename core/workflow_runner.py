import json
import random
import shutil
from pathlib import Path
from .comfy_client import (
    COMFY_OUTPUT_DIR,
    FPS,
    REFINE_CFG,
    batched,
    free_vram,
    load_json_tolerant,
    queue_prompt,
    queue_prompts,
    set_output_prefix,
    upload_image,
    wait_for_all,
    wait_for_completion,
)


def run_acestep(
    wf_path: Path,
    tags: str,
    lyrics: str,
    duration: float,
    dst: Path,
    bpm: int = 0,
    keyscale: str = "",
    use_lm: bool = True,
) -> bool:
  if not wf_path.exists():
    return False
  wf = load_json_tolerant(wf_path)
  seed = random.randint(1, 2**32 - 1)
  for node in wf.values():
    ctype = node.get("class_type", "")
    inputs = node.get("inputs", {})
    if "ACEStep" in ctype or "Audio" in ctype or "TextEncode" in ctype:
      if "tags" in inputs:
        inputs["tags"] = tags
      if "prompt" in inputs:
        inputs["prompt"] = tags
      if "lyrics" in inputs:
        inputs["lyrics"] = lyrics
      if "duration" in inputs:
        inputs["duration"] = float(duration)
      if "seconds" in inputs:
        inputs["seconds"] = float(duration)
      if "bpm" in inputs and bpm:
        inputs["bpm"] = int(bpm)
      if "keyscale" in inputs and keyscale:
        inputs["keyscale"] = keyscale
      if "generate_audio_codes" in inputs:
        inputs["generate_audio_codes"] = bool(use_lm)
    if "seed" in inputs:
      inputs["seed"] = seed

  pid = queue_prompt(wf)
  hist = wait_for_completion(pid)
  return _copy_audio(hist, dst)


def _copy_audio(history: dict, dst: Path) -> bool:
  copied = False
  for out in history.get("outputs", {}).values():
    for audio in out.get("audio") or out.get("audios") or []:
      src = COMFY_OUTPUT_DIR / audio.get("subfolder", "") / audio["filename"]
      final_dst = dst.with_suffix(src.suffix or dst.suffix or ".flac")
      if src.exists():
        shutil.copy2(src, final_dst)
        print(f"  -> 音频已保存至: {final_dst}")
        copied = True
  return copied


def _copy_images(history: dict, dst: Path) -> bool:
  copied = False
  for out in history.get("outputs", {}).values():
    for img in out.get("images") or []:
      src = COMFY_OUTPUT_DIR / img.get("subfolder", "") / img["filename"]
      if src.exists():
        shutil.copy2(src, dst)
        copied = True
  return copied


def _copy_videos(history: dict, dst: Path) -> bool:
  copied = False
  for out in history.get("outputs", {}).values():
    for item in (out.get("videos") or out.get("gifs") or out.get("images") or []):
      filename = str(item.get("filename", ""))
      if not filename.lower().endswith((".mp4", ".webm", ".mov", ".mkv")):
        continue
      src = COMFY_OUTPUT_DIR / item.get("subfolder", "") / filename
      if src.exists():
        shutil.copy2(src, dst)
        copied = True
  return copied


def render_keyframes(
    wf_path: Path,
    project: dict,
    shots: list,
    keyframes_dir: Path,
    mode: str = "mv",
):
  """Prepare all pending first-frame workflows, submit in batches, map by key."""
  if not wf_path.exists():
    print(f">>> 未检测到 {wf_path.name}，跳过首帧生成。")
    return {}
  label = "横屏 MV 首帧" if mode == "mv" else "竖屏首帧定妆图"
  base_wf = load_json_tolerant(wf_path)
  style_seed = random.randint(1, 2**32 - 1)
  anchor = project.get("character_anchor", "")
  proj_style = project.get("style_suffix", "")
  proj_neg = project.get("negative_prompt", "")
  status, tasks = {}, []

  for shot in shots:
    sid = shot["shot_id"]
    dst = keyframes_dir / f"{sid:03d}.png"
    if dst.exists():
      print(f"  -> 第 {sid:03d} 镜首帧已存在，自动跳过。")
      status[sid] = "skipped"
      continue
    try:
      raw_prompt = shot.get("keyframe_t2i_prompt", "")
      low_p = raw_prompt.lower()
      empty_scene = any(k in low_p for k in ("nobody", "no people", "empty room", "empty shot"))
      other_char = any(
          k in low_p
          for k in (
              "another girl", "another boy", "girl below",
              "girl standing in the rubble", "stranger", "passerby",
              "silhouette of a long-haired",
          )
      )
      use_anchor = bool(
          anchor and not empty_scene and not other_char
          and not shot.get("no_anchor") and anchor.lower() not in low_p
      )
      body = f"{raw_prompt}, {proj_style}" if proj_style else raw_prompt
      if mode == "mv":
        if "piano key" in low_p or "keyboard" in low_p:
          body += ", black and white ivory piano keys only, no letters, no printed characters"
        if "hand" in low_p or "finger" in low_p or "fingertip" in low_p:
          body += ", anatomically correct hand with five fingers, natural relaxed fingers"
        t2i_prompt = f"{body}, character reference: {anchor}" if use_anchor else body
      else:
        t2i_prompt = f"{anchor}, {body}" if use_anchor else body

      wf = json.loads(json.dumps(base_wf))
      for node in wf.values():
        ctype = node.get("class_type", "")
        inputs = node.get("inputs", {})
        if "CLIPTextEncode" in ctype or "Text" in ctype:
          meta_title = str(node.get("_meta", {}).get("title", "")).lower()
          if "neg" not in meta_title:
            if "text" in inputs:
              inputs["text"] = t2i_prompt
            elif "prompt" in inputs:
              inputs["prompt"] = t2i_prompt
        if proj_neg and "negative_prompt" in inputs:
          inputs["negative_prompt"] = proj_neg
        if "seed" in inputs:
          inputs["seed"] = style_seed + sid
      set_output_prefix(wf, f"keyframe/{sid:03d}_")
      tasks.append((sid, wf, dst))
      print(f"  已准备第 {sid:03d} 镜{label}工作流")
    except Exception as exc:
      status[sid] = "failed"
      print(f"  [失败] 第 {sid:03d} 镜{label}工作流准备失败：{exc}")

  if tasks:
    print(f"\n================ 批量绘制 {len(tasks)} 张{label} ================")
    submissions = {}
    for batch in batched(tasks):
      submissions.update(queue_prompts([(sid, wf) for sid, wf, _ in batch]))
    results = wait_for_all(submissions)
    for sid, _wf, dst in tasks:
      result = results.get(sid) or {}
      if result.get("status") == "success" and _copy_images(result.get("history") or {}, dst):
        status[sid] = "success"
        print(f"    已保存首帧: {dst}")
      else:
        status[sid] = "failed"
        print(f"  [失败] 第 {sid:03d} 镜{label}渲染失败：{result.get('error') or '未捕获到图像输出'}")
  free_vram()
  return status


def render_h3_videos(
    wf_path: Path,
    shots: list,
    keyframes_dir: Path,
    out_dir: Path,
    durations: list = None,
    label: str = "视频",
):
  """Prepare all pending video workflows (uploads first), batch submit, map by key."""
  base_wf = load_json_tolerant(wf_path)
  status, tasks = {}, []

  for idx, shot in enumerate(shots):
    sid = shot["shot_id"]
    dur = (
        float(durations[idx])
        if durations and idx < len(durations)
        else float(shot.get("duration", 4))
    )
    dst = out_dir / f"shot_{sid:03d}.mp4"
    if dst.exists():
      print(f"  -> 第 {sid:03d} 镜{label}已存在，自动跳过（支持单镜删除重做）。")
      status[sid] = "skipped"
      continue
    try:
      climax = shot.get("is_climax", False)
      refine_enabled = bool(REFINE_CFG.get("enabled", True)) and climax
      prompt = shot["h3_motion_prompt"]
      img_file = keyframes_dir / f"{sid:03d}.png"
      uploaded_img_name = upload_image(img_file) if img_file.exists() else None

      wf = json.loads(json.dumps(base_wf))
      seed = random.randint(1, 2**32 - 1)
      target_frames = max(24, int(round(dur * FPS / 4.0)) * 4)

      refine_ids = [
          k for k, v in wf.items() if v.get("class_type") == "MiniMaxH3DirectorRefine"
      ]
      if refine_enabled:
        for k in refine_ids:
          wf[k].setdefault("inputs", {})["passes"] = int(REFINE_CFG.get("passes") or 1)
          sig_link = wf[k]["inputs"].get("sigmas")
          if isinstance(sig_link, list) and str(sig_link[0]) in wf:
            sched_inp = wf[str(sig_link[0])].setdefault("inputs", {})
            if "steps" in REFINE_CFG:
              sched_inp["steps"] = int(REFINE_CFG["steps"])
            if "denoise" in REFINE_CFG:
              sched_inp["denoise"] = float(REFINE_CFG["denoise"])
      else:
        for k in refine_ids:
          wf.pop(k, None)
        for v in wf.values():
          for key, val in list(v.get("inputs", {}).items()):
            if isinstance(val, list) and len(val) == 2 and str(val[0]) in refine_ids:
              v["inputs"].pop(key, None)
          if "MiniMaxH3Director" in v.get("class_type", "") and "Refine" not in v.get("class_type", ""):
            v.get("inputs", {}).pop("clear_vram_before_refine", None)

      wf_steps = 2
      for n in wf.values():
        if n.get("class_type") == "pi-Flow Scheduler":
          wf_steps = int(n.get("inputs", {}).get("steps", 2))

      for node in wf.values():
        ctype = node.get("class_type", "")
        inputs = node.get("inputs", {})
        if ctype == "LoadImage" and uploaded_img_name:
          inputs["image"] = uploaded_img_name
        if "MiniMaxH3Director" in ctype and "Refine" not in ctype:
          inputs["seed"] = seed
          inputs["control_after_generate"] = "fixed"
          inputs["steps"] = wf_steps
          inputs["cfg"] = 1.0
          for f_key in ["total_frames", "num_frames", "frames", "length"]:
            if f_key in inputs:
              inputs[f_key] = target_frames
          if isinstance(inputs.get("timeline_data"), str):
            try:
              tl = json.loads(inputs["timeline_data"])
              tl["totalFrames"] = target_frames
              tl["durationSec"] = round(target_frames / FPS, 3)
              inputs["timeline_data"] = json.dumps(tl)
            except Exception:
              pass
          for k in ["global_prompt", "prompt", "positive_prompt", "text"]:
            if k in inputs:
              inputs[k] = prompt
        if "GroupImageToVideo" in ctype and "prompt" in inputs:
          inputs["prompt"] = prompt
          if "duration_sec" in inputs:
            inputs["duration_sec"] = round(target_frames / FPS, 3)

      tag = f"{dur:.2f}s | 高潮二采精修" if refine_enabled else f"{dur:.2f}s | 2步极速直出"
      print(f"  已准备第 {sid:03d} 镜{label}工作流 [{tag}]")
      set_output_prefix(wf, f"video/{sid:03d}_")
      tasks.append((sid, wf, dst))
    except Exception as exc:
      status[sid] = "failed"
      print(f"  [失败] 第 {sid:03d} 镜{label}工作流准备失败：{exc}")

  if tasks:
    print(f"\n================ 批量渲染 {len(tasks)} 段{label} ================")
    submissions = {}
    for batch in batched(tasks):
      submissions.update(queue_prompts([(sid, wf) for sid, wf, _ in batch]))
    results = wait_for_all(submissions)
    for sid, _wf, dst in tasks:
      result = results.get(sid) or {}
      if result.get("status") == "success" and _copy_videos(result.get("history") or {}, dst):
        status[sid] = "success"
        print(f"    已保存视频: {dst}")
      else:
        status[sid] = "failed"
        print(
            f"  [失败] 第 {sid:03d} 镜{label}渲染失败：{result.get('error') or '未捕获到视频输出，请检查工作流末尾保存节点'}"
        )
  return status
