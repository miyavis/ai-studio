import json
import random
import shutil
import urllib.request
from pathlib import Path
from .comfy_client import (
    BASE_DIR,
    CFG,
    COMFY_OUTPUT_DIR,
    COMFY_URL,
    FPS,
    REFINE_CFG,
    batched,
    free_vram,
    load_json_tolerant,
    queue_prompt,
    queue_prompts,
    set_output_prefix,
    upload_audio,
    upload_image,
    wait_for_all,
    wait_for_completion,
)
from .h3_grid import H3_MAX_FRAMES, h3_frames_for_duration
from .h3_prompt import (
    DEFAULT_MUSIC, DEFAULT_SOUNDSCAPE, build_i2va_prompt, build_r2va_prompt,
    max_time_marker,
)
from .render_cache import (
    file_signature,
    fingerprint,
    is_fresh,
    record,
    stable_seed,
    workflow_signature,
)
from .workflow_template import find_nodes, matches, set_params

# 全量重渲时一批任务的总等待上限。原来固定 1200s，任务数一多后段必然"假超时"。
TASK_TIMEOUT_SEC = int(CFG.get("task_timeout_sec", 14400) or 14400)
# 需要强制重渲的镜号；其余镜头仍严格按指纹判断是否跳过。
FORCE_SHOTS = {int(i) for i in ((CFG.get("render_cache") or {}).get("force_shots") or [])}
# 生成时音画联合：有台词的镜用 r2v 接 TTS，让 H3 直接生成对口型。
AUDIO_DRIVEN_ENABLED = bool((CFG.get("h3_audio_driven") or {}).get("enabled", True))


def target_resolution(wf_path: Path) -> tuple[int, int] | None:
  """Read the render size from the H3 workflow instead of hardcoding it.

  The Director node owns the real output dimensions; fall back to any other
  node carrying width/height (e.g. the timeline payload) for older workflows.
  """
  if not wf_path.exists():
    return None
  wf = load_json_tolerant(wf_path)
  director = None
  fallback = None
  for node in wf.values():
    inputs = node.get("inputs", {}) or {}
    w, h = inputs.get("width"), inputs.get("height")
    if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
      pair = (w, h)
      if matches(node, "director"):
        director = pair
      elif fallback is None:
        fallback = pair
  return director or fallback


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
  for _key, node in find_nodes(wf, "acestep"):
    set_params(node, "tags", tags)
    set_params(node, "prompt", tags)
    set_params(node, "lyrics", lyrics)
    set_params(node, "duration", float(duration))
    if bpm:
      set_params(node, "bpm", int(bpm))
    if keyscale:
      set_params(node, "keyscale", keyscale)
    set_params(node, "audio_codes", bool(use_lm))
  for node in wf.values():
    set_params(node, "seed", seed)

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
  wf_sig = workflow_signature(wf_path)
  anchor = project.get("character_anchor", "")
  proj_style = project.get("style_suffix", "")
  proj_neg = project.get("negative_prompt", "")
  ref_uploaded = None
  ref_image = str(project.get("character_ref_image", "") or "").strip()
  if ref_image:
    ref_path = Path(ref_image)
    if not ref_path.is_absolute():
      ref_path = BASE_DIR / ref_image
    if ref_path.is_file():
      ref_uploaded = upload_image(ref_path)
      print(f"  已上传角色参考图：{ref_path.name}")
    else:
      print(f"  [提示] character_ref_image 不存在：{ref_path}，本次仍按纯文本锚点生成。")
  ref_prefix = (
      "Picture 1 shows the character reference; keep the face, hair and outfit consistent. "
      if ref_uploaded else ""
  )
  # Reference is only injected for shots that actually use the character anchor.
  # no_anchor shots (empty scenes, extras, insert shots) must stay character-free.
  status, tasks, fingerprints = {}, [], {}

  for shot in shots:
    sid = shot["shot_id"]
    dst = keyframes_dir / f"{sid:03d}.png"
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
      shot_ref = bool(ref_uploaded and not shot.get("no_anchor"))
      if shot_ref:
        t2i_prompt = ref_prefix + t2i_prompt

      seed = stable_seed("keyframe", mode, sid, t2i_prompt, anchor, proj_style, proj_neg, ref_image, wf_sig)
      fp = fingerprint(
          "keyframe", mode, sid, t2i_prompt, anchor, proj_style,
          proj_neg, ref_image, wf_sig, seed,
      )
      if is_fresh(keyframes_dir, f"keyframe_{sid}", fp, dst, force=sid in FORCE_SHOTS):
        print(f"  -> 第 {sid:03d} 镜首帧已存在且输入未变，自动跳过。")
        status[sid] = "skipped"
        continue

      wf = json.loads(json.dumps(base_wf))
      if shot_ref:
        ref_node = str(max(int(k) for k in wf if str(k).isdigit()) + 1)
        wf[ref_node] = {
            "class_type": "LoadImage",
            "inputs": {"image": ref_uploaded},
            "_meta": {"title": "角色参考图"},
        }
        for _key, node in find_nodes(wf, "ref_image_text"):
          node.setdefault("inputs", {})["images"] = {"image_1": [ref_node, 0]}
      for _key, node in find_nodes(wf, "text_encode"):
        meta_title = str(node.get("_meta", {}).get("title", "")).lower()
        if "neg" in meta_title:
          continue
        set_params(node, "prompt", t2i_prompt)
        if proj_neg:
          set_params(node, "negative", proj_neg)
      for node in wf.values():
        set_params(node, "seed", seed)
      set_output_prefix(wf, f"keyframe/{sid:03d}_")
      tasks.append((sid, wf, dst))
      fingerprints[sid] = fp
      print(f"  已准备第 {sid:03d} 镜{label}工作流")
    except Exception as exc:
      status[sid] = "failed"
      print(f"  [失败] 第 {sid:03d} 镜{label}工作流准备失败：{exc}")

  if tasks:
    print(f"\n================ 批量绘制 {len(tasks)} 张{label} ================")
    submissions = {}
    for batch in batched(tasks):
      submissions.update(queue_prompts([(sid, wf) for sid, wf, _ in batch]))
    results = wait_for_all(submissions, timeout_sec=TASK_TIMEOUT_SEC)
    for sid, _wf, dst in tasks:
      result = results.get(sid) or {}
      if result.get("status") == "success" and _copy_images(result.get("history") or {}, dst):
        status[sid] = "success"
        record(keyframes_dir, f"keyframe_{sid}", fingerprints[sid])
        print(f"    已保存首帧: {dst}")
      else:
        status[sid] = "failed"
        print(f"  [失败] 第 {sid:03d} 镜{label}渲染失败：{result.get('error') or '未捕获到图像输出'}")
  free_vram()
  return status


def _h3_r2v_task_type() -> str | None:
  """Ask ComfyUI for the exact r2v task_type label (localised string)."""
  try:
    with urllib.request.urlopen(
        f"{COMFY_URL}/object_info/MiniMaxH3Director", timeout=15) as resp:
      info = json.load(resp)["MiniMaxH3Director"]
    for label in info["input"]["required"]["task_type"][0]:
      if str(label).startswith("r2v"):
        return label
  except Exception:
    pass
  return None


def _find_voice_file(tts_dir: Path, sid: int) -> Path | None:
  for ext in (".flac", ".wav", ".mp3"):
    candidate = tts_dir / f"voice_{sid:03d}{ext}"
    if candidate.is_file() and candidate.stat().st_size > 200:
      return candidate
  return None


def _apply_r2v_audio(wf: dict, audio_name: str, prompt: str, duration: float,
                     task_type: str) -> bool:
  """Convert an i2v workflow to r2v so H3 generates lips from the TTS audio.

  Keeps the existing LoadImage node as <Picture 1>, adds a LoadAudio node as
  <Audio 1>, and rebinds the Director from i2v_groups to r2v_groups.
  """
  image_nodes = find_nodes(wf, "load_image")
  group_nodes = find_nodes(wf, "i2v_group")
  if not image_nodes or not group_nodes or not task_type:
    return False
  image_id = image_nodes[0][0]
  audio_id = str(max(int(k) for k in wf if str(k).isdigit()) + 1)
  wf[audio_id] = {"class_type": "LoadAudio", "inputs": {"audio": audio_name}}
  group_ids = []
  for gid, _node in group_nodes:
    group_ids.append(gid)
    wf[gid] = {
        "class_type": "MiniMaxH3DirectorGroupReferenceToVideo",
        "inputs": {
            "prompt": prompt,
            "duration_sec": duration,
            "ref_image_size": "match",
            "ref_images": {"ref_image_0": [image_id, 0]},
            "ref_audios": {"ref_audio_0": [audio_id, 0]},
        },
    }
  for _k, node in find_nodes(wf, "director"):
    inputs = node.setdefault("inputs", {})
    inputs.pop("i2v_groups", None)
    inputs["r2v_groups"] = [group_ids[0], 0]
    inputs["task_type"] = task_type
  return True


def render_h3_videos(
    wf_path: Path,
    shots: list,
    keyframes_dir: Path,
    out_dir: Path,
    durations: list = None,
    label: str = "视频",
    project: dict = None,
    audio_driven: bool | None = None,
):
  """Prepare all pending video workflows (uploads first), batch submit, map by key."""
  if audio_driven is None:
    audio_driven = AUDIO_DRIVEN_ENABLED
  base_wf = load_json_tolerant(wf_path)
  wf_sig = workflow_signature(wf_path)
  refine_sig = fingerprint(json.dumps(REFINE_CFG, sort_keys=True, ensure_ascii=False))
  status, tasks, fingerprints = {}, [], {}

  for idx, shot in enumerate(shots):
    sid = shot["shot_id"]
    dur = (
        float(durations[idx])
        if durations and idx < len(durations)
        else float(shot.get("duration", 4))
    )
    dst = out_dir / f"shot_{sid:03d}.mp4"
    try:
      climax = shot.get("is_climax", False)
      refine_scope = str(REFINE_CFG.get("apply_to", "climax")).lower()
      refine_enabled = bool(REFINE_CFG.get("enabled", True)) and (
          refine_scope == "all" or (refine_scope == "climax" and climax)
      )
      raw_prompt = shot["h3_motion_prompt"]
      proj = project or {}
      voice_file = (
          _find_voice_file(out_dir / "tts", sid)
          if str(shot.get("narration") or "").strip() else None
      )
      use_r2v = bool(audio_driven) and voice_file is not None
      soundscape = proj.get("h3_soundscape") or DEFAULT_SOUNDSCAPE
      music = proj.get("h3_music") or DEFAULT_MUSIC
      prompt = (
          build_r2va_prompt(
              raw_prompt, proj, soundscape, music,
              narration=str(shot.get("narration") or ""),
              emotion=str(shot.get("emotion") or ""),
          )
          if use_r2v else build_i2va_prompt(raw_prompt, soundscape, music)
      )
      marker_end = max_time_marker(raw_prompt)
      if marker_end > dur + 1e-3:
        print(
            f"  [提示] 第 {sid:03d} 镜提示词时间点到 {marker_end:.2f}s，"
            f"超过该镜时长 {dur:.2f}s，尾部动作会被截断。"
        )
      img_file = keyframes_dir / f"{sid:03d}.png"
      img_sig = file_signature(img_file)

      voice_sig = (
          file_signature(voice_file) if use_r2v and voice_file is not None else ""
      )
      seed = stable_seed(
          "video", sid, prompt, dur, wf_sig, img_sig, refine_sig, refine_enabled,
          voice_sig, use_r2v,
      )
      fp = fingerprint(
          "video", sid, prompt, dur, wf_sig, img_sig,
          refine_sig, refine_enabled, seed, voice_sig, use_r2v,
      )
      if is_fresh(out_dir, f"video_{sid}", fp, dst, force=sid in FORCE_SHOTS):
        print(f"  -> 第 {sid:03d} 镜{label}已存在且输入未变，自动跳过（支持单镜删除重做）。")
        status[sid] = "skipped"
        continue

      uploaded_img_name = upload_image(img_file) if img_file.exists() else None
      wf = json.loads(json.dumps(base_wf))
      if use_r2v:
        uploaded_voice = upload_audio(voice_file)
        duration = round(h3_frames_for_duration(dur, FPS) / FPS, 3)
        converted = _apply_r2v_audio(
            wf, uploaded_voice, prompt, duration, _h3_r2v_task_type() or "")
        if not converted:
          raise RuntimeError("H3 r2v 改造失败：工作流缺少首帧/i2v 组节点")
      requested_frames = int(round(dur * FPS))
      target_frames = h3_frames_for_duration(dur, FPS)
      if requested_frames > H3_MAX_FRAMES:
        print(
            f"  [提示] 第 {sid:03d} 镜请求 {dur:.2f}s（{requested_frames} 帧），"
            f"超过 H3 训练上限 15s / {H3_MAX_FRAMES} 帧，已按上限渲染；请拆镜或缩短旁白。"
        )

      refine_ids = [k for k, _ in find_nodes(wf, "director_refine")]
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
        for _k, v in find_nodes(wf, "director"):
          v.get("inputs", {}).pop("clear_vram_before_refine", None)

      wf_steps = 2
      for _k, n in find_nodes(wf, "scheduler"):
        wf_steps = int(n.get("inputs", {}).get("steps", 2))

      if uploaded_img_name:
        for _k, node in find_nodes(wf, "load_image"):
          node.setdefault("inputs", {})["image"] = uploaded_img_name
      for _k, node in find_nodes(wf, "director"):
        inputs = node.setdefault("inputs", {})
        set_params(node, "seed", seed)
        inputs["control_after_generate"] = "fixed"
        set_params(node, "steps", wf_steps)
        inputs["cfg"] = 1.0
        set_params(node, "frames", target_frames)
        if isinstance(inputs.get("timeline_data"), str):
          try:
            tl = json.loads(inputs["timeline_data"])
            tl["totalFrames"] = target_frames
            tl["durationSec"] = round(target_frames / FPS, 3)
            inputs["timeline_data"] = json.dumps(tl)
          except Exception:
            pass
        set_params(node, "prompt", prompt)
      for _k, node in find_nodes(wf, "i2v_group"):
        set_params(node, "prompt", prompt)
        set_params(node, "duration", round(target_frames / FPS, 3))

      tag = (
          f"{dur:.2f}s | 渲染 {target_frames} 帧"
          + (" | r2v 音画联合（TTS 驱动口型）" if use_r2v else " | i2v 首帧直出")
          + (f" | latent_upscale 精修（{refine_scope}）" if refine_enabled else " | 2步极速直出")
      )
      print(f"  已准备第 {sid:03d} 镜{label}工作流 [{tag}]")
      set_output_prefix(wf, f"video/{sid:03d}_")
      tasks.append((sid, wf, dst))
      fingerprints[sid] = fp
    except Exception as exc:
      status[sid] = "failed"
      print(f"  [失败] 第 {sid:03d} 镜{label}工作流准备失败：{exc}")

  if tasks:
    print(f"\n================ 批量渲染 {len(tasks)} 段{label} ================")
    submissions = {}
    for batch in batched(tasks):
      submissions.update(queue_prompts([(sid, wf) for sid, wf, _ in batch]))
    results = wait_for_all(submissions, timeout_sec=TASK_TIMEOUT_SEC)
    for sid, _wf, dst in tasks:
      result = results.get(sid) or {}
      if result.get("status") == "success" and _copy_videos(result.get("history") or {}, dst):
        status[sid] = "success"
        record(out_dir, f"video_{sid}", fingerprints[sid])
        print(f"    已保存视频: {dst}")
      else:
        status[sid] = "failed"
        print(
            f"  [失败] 第 {sid:03d} 镜{label}渲染失败：{result.get('error') or '未捕获到视频输出，请检查工作流末尾保存节点'}"
        )
  return status
