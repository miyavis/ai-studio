import json
import random
import re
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
from .h3_grid import (
    H3_MAX_FRAMES, h3_frames_for_duration, h3_frames_for_duration_nearest,
)
from .h3_prompt import (
    DEFAULT_MUSIC, DEFAULT_SOUNDSCAPE, build_i2va_prompt, build_r2va_prompt,
    first_frame_clause, max_time_marker, resolve_voice_mode,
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

TASK_TIMEOUT_SEC = int(CFG.get("task_timeout_sec", 14400) or 14400)
FORCE_SHOTS = {int(i) for i in ((CFG.get("render_cache") or {}).get("force_shots") or [])}
AUDIO_DRIVEN_ENABLED = bool((CFG.get("h3_audio_driven") or {}).get("enabled", True))


def _norm_ws(text: str) -> str:
  return re.sub(r"[\s,.;:]+", " ", (text or "").lower()).strip()


def target_resolution(wf_path: Path) -> tuple[int, int] | None:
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


INSTRUMENTAL_MARKER_RE = re.compile(r"^\s*\[instrumental\]\s*$", re.IGNORECASE)


def apply_acestep_params(
    wf: dict,
    tags: str,
    lyrics: str,
    duration: float,
    bpm: int = 0,
    keyscale: str = "",
    use_lm: bool = True,
    seed: int | None = None,
) -> int:
  effective_seed = int(seed) if seed else random.randint(1, 2**32 - 1)
  text = (lyrics or "").strip()
  instrumental = not text or bool(INSTRUMENTAL_MARKER_RE.match(text))
  for _key, node in find_nodes(wf, "acestep"):
    set_params(node, "tags", tags)
    set_params(node, "prompt", tags)
    set_params(node, "lyrics", lyrics)
    set_params(node, "duration", float(duration))
    if instrumental:
      set_params(node, "language", "unknown")
    if bpm:
      set_params(node, "bpm", int(bpm))
    if keyscale:
      set_params(node, "keyscale", keyscale)
    set_params(node, "audio_codes", bool(use_lm))
  for node in wf.values():
    set_params(node, "seed", effective_seed)
  return effective_seed


def run_acestep(
    wf_path: Path,
    tags: str,
    lyrics: str,
    duration: float,
    dst: Path,
    bpm: int = 0,
    keyscale: str = "",
    use_lm: bool = True,
    seed: int | None = None,
) -> bool:
  if not wf_path.exists():
    return False
  wf = load_json_tolerant(wf_path)
  effective_seed = apply_acestep_params(
      wf, tags, lyrics, duration, bpm=bpm, keyscale=keyscale, use_lm=use_lm, seed=seed
  )
  print(f"  [配乐] seed={effective_seed}" + ("（固定复现）" if seed else "（随机，重跑会换编曲）"))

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


def _is_anchor_shot(shot: dict, anchor: str) -> bool:
  """Determine whether a shot features the main anchor character."""
  if not anchor or shot.get("no_anchor"):
    return False
  low_p = str(shot.get("keyframe_t2i_prompt") or "").lower()
  if any(k in low_p for k in ("nobody", "no people", "empty room", "empty shot")):
    return False
  if any(
      k in low_p
      for k in (
          "another girl", "another boy", "girl below",
          "girl standing in the rubble", "stranger", "passerby",
          "silhouette of a long-haired",
      )
  ):
    return False
  return True


def _pick_bootstrap_anchor_sid(shots: list, anchor: str) -> int | None:
  """Pick the best shot to auto-generate character_ref.png when missing."""
  candidates = [s for s in shots if _is_anchor_shot(s, anchor)]
  if not candidates:
    return None
  # 优先挑选正脸/非背影且带口型的镜头作为定妆基准；其次选普通主角镜头
  for s in candidates:
    if s.get("lip_sync") is True:
      return int(s["shot_id"])
  for s in candidates:
    low_p = str(s.get("keyframe_t2i_prompt") or "").lower()
    if "back view" not in low_p and "behind" not in low_p:
      return int(s["shot_id"])
  return int(candidates[0]["shot_id"])


def _build_single_keyframe_task(
    shot: dict,
    *,
    base_wf: dict,
    wf_sig: str,
    keyframes_dir: Path,
    mode: str,
    anchor: str,
    norm_anchor: str,
    proj_style: str,
    proj_neg: str,
    ref_uploaded: str | None,
    ref_sig: str,
) -> tuple[str, tuple[int, dict, Path] | None, str | None]:
  """Build a single keyframe workflow task. Returns (status_tag, task_tuple, fingerprint)."""
  sid = shot["shot_id"]
  dst = keyframes_dir / f"{sid:03d}.png"
  raw_prompt = str(shot.get("keyframe_t2i_prompt") or "").strip()
  low_p = raw_prompt.lower()
  norm_p = _norm_ws(raw_prompt)
  already_has_anchor = bool(norm_anchor and norm_anchor in norm_p)
  use_anchor = _is_anchor_shot(shot, anchor) and not already_has_anchor

  body = f"{raw_prompt.rstrip('.')}. {proj_style}" if proj_style else raw_prompt
  if mode == "mv":
    if "piano key" in low_p or "keyboard" in low_p:
      body += ", clean unmarked ivory and ebony piano keys with smooth blank surfaces"
    if "hand" in low_p or "finger" in low_p or "fingertip" in low_p:
      body += ", anatomically accurate five-fingered hand with natural relaxed joint proportions"
    t2i_prompt = f"{body.rstrip('.')}. Subject details: {anchor}" if use_anchor else body
  else:
    t2i_prompt = f"{anchor.rstrip('.')}. {body}" if use_anchor else body

  shot_ref = bool(ref_uploaded and not shot.get("no_anchor"))
  if shot_ref:
    ref_prefix = (
        "Picture 1 shows the character reference; keep the face, hair and outfit consistent. "
    )
    t2i_prompt = ref_prefix + t2i_prompt

  # 稳定种子仍包含 proj_neg，但断点续跑指纹排除 proj_neg，防止改全局负面词导致全片重渲
  seed = stable_seed("keyframe", mode, sid, t2i_prompt, anchor, proj_style, proj_neg, ref_sig, wf_sig)
  fp = fingerprint(
      "keyframe", mode, sid, t2i_prompt, anchor, proj_style, ref_sig, wf_sig, seed,
  )
  if is_fresh(keyframes_dir, f"keyframe_{sid}", fp, dst, force=sid in FORCE_SHOTS):
    return "skipped", None, fp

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
  return "pending", (sid, wf, dst), fp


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
  if not wf_path.exists():
    print(f">>> 未检测到 {wf_path.name}，跳过首帧生成。")
    return {}
  label = "横屏 MV 首帧" if mode == "mv" else "竖屏首帧定妆图"
  base_wf = load_json_tolerant(wf_path)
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
      ref_path = BASE_DIR / ref_image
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
          sub = queue_prompts([(boot_sid, boot_task[1])])
          res = wait_for_all(sub, timeout_sec=TASK_TIMEOUT_SEC).get(boot_sid) or {}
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

  if ref_path is not None and ref_path.is_file():
    ref_uploaded = upload_image(ref_path)
    ref_sig = file_signature(ref_path)
    print(f"  已加载角色参考图：{ref_path.name}")

  # 2. 构建其余所有镜头首帧任务
  for shot in shots:
    sid = shot["shot_id"]
    if sid in status:
      continue
    try:
      st, task_item, fp = _build_single_keyframe_task(
          shot,
          base_wf=base_wf,
          wf_sig=wf_sig,
          keyframes_dir=keyframes_dir,
          mode=mode,
          anchor=anchor,
          norm_anchor=norm_anchor,
          proj_style=proj_style,
          proj_neg=proj_neg,
          ref_uploaded=ref_uploaded,
          ref_sig=ref_sig,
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
      speaker = str(shot.get("speaker") or "").strip()
      voice_mode, onscreen_speaker, subject_visible = resolve_voice_mode(proj, shot)
      use_r2v = bool(audio_driven) and voice_file is not None and voice_mode == "r2v"
      if voice_file is not None and not use_r2v:
        print(
            f"  [提示] 第 {sid:03d} 镜台词为画外音（{speaker or '未标注'}），"
            f"改走 i2v，台词由后期 TTS 轨承担，不驱动画面内口型。"
        )
      soundscape = proj.get("h3_soundscape") or DEFAULT_SOUNDSCAPE
      music = proj.get("h3_music") or DEFAULT_MUSIC
      composition = first_frame_clause(str(shot.get("keyframe_t2i_prompt") or ""))
      if use_r2v:
        prompt = build_r2va_prompt(
            raw_prompt, proj, soundscape, music,
            narration=str(shot.get("narration") or ""),
            emotion=str(shot.get("emotion_en") or shot.get("emotion") or ""),
            speaker=speaker,
            onscreen_speaker=onscreen_speaker,
            subject_visible=subject_visible,
            composition=composition,
        )
      else:
        prompt = build_i2va_prompt(
            raw_prompt, soundscape, music,
            style=str(proj.get("style_suffix") or ""),
            subject=(
                str(proj.get("character_anchor") or "") if subject_visible else ""
            ),
            composition=composition,
        )
      marker_end = max_time_marker(raw_prompt)
      if marker_end > dur + 1e-3:
        print(
            f"  [提示] 第 {sid:03d} 镜提示词时间点到 {marker_end:.2f}s，"
            f"超过该镜时长 {dur:.2f}s，尾部动作会被截断。"
        )
      img_file = keyframes_dir / f"{sid:03d}.png"
      img_sig = file_signature(img_file)

      # r2v 镜必须保证视频时长 >= 音频时长，否则口型会在音频结束前提前收束；
      # 统一用向上吸附，多余帧由 concat_video_segments 端 tpad 截断/定格补齐，
      # 绝不让 H3 渲染出的帧数低于音频帧数。
      requested_frames = int(round(dur * FPS))
      target_frames = h3_frames_for_duration(dur, FPS)

      voice_sig = (
          file_signature(voice_file) if use_r2v and voice_file is not None else ""
      )
      seed = stable_seed(
          "video", sid, prompt, dur, wf_sig, img_sig, refine_sig, refine_enabled,
          voice_sig, use_r2v, target_frames,
      )
      fp = fingerprint(
          "video", sid, prompt, dur, wf_sig, img_sig,
          refine_sig, refine_enabled, seed, voice_sig, use_r2v, target_frames,
      )
      if is_fresh(out_dir, f"video_{sid}", fp, dst, force=sid in FORCE_SHOTS):
        print(f"  -> 第 {sid:03d} 镜{label}已存在且输入未变，自动跳过（支持单镜删除重做）。")
        status[sid] = "skipped"
        continue

      uploaded_img_name = upload_image(img_file) if img_file.exists() else None
      wf = json.loads(json.dumps(base_wf))
      if requested_frames > H3_MAX_FRAMES:
        print(
            f"  [提示] 第 {sid:03d} 镜请求 {dur:.2f}s（{requested_frames} 帧），"
            f"超过 H3 训练上限 15s / {H3_MAX_FRAMES} 帧，已按上限渲染；请拆镜或缩短旁白。"
        )
      if use_r2v:
        uploaded_voice = upload_audio(voice_file)
        converted = _apply_r2v_audio(
            wf, uploaded_voice, prompt, round(target_frames / FPS, 3),
            _h3_r2v_task_type() or "")
        if not converted:
          raise RuntimeError("H3 r2v 改造失败：工作流缺少首帧/i2v 组节点")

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
