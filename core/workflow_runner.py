import json
import random
import re
import shutil
import tempfile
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
from .media_utils import run_ffmpeg
from .h3_prompt import (
    DEFAULT_MUSIC, DEFAULT_SOUNDSCAPE, build_fl2va_prompt, build_i2va_prompt,
    build_pika_ref2va_prompt, build_r2va_prompt, first_frame_clause,
    has_song_vocals, resolve_shot_cast, resolve_voice_mode, tailframe_prompt,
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
from .voice_cache import matching_voice

TASK_TIMEOUT_SEC = int(CFG.get("task_timeout_sec", 14400) or 14400)
FORCE_SHOTS = {int(i) for i in ((CFG.get("render_cache") or {}).get("force_shots") or [])}
# 旧 i2v+r2v 旁路开关已废弃：口型统一由 h3_backend 选择的后端处理
# （Pika Ref2VA 用参考音频、pi-H3 FL2VA 用原生对白）。audio_driven 参数
# 仅为兼容调用签名保留，不再从 config 读取。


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
    elif not str(node.get("inputs", {}).get("language") or "").strip():
      set_params(node, "language", "zh" if re.search(r"[\u4e00-\u9fff]", text) else "unknown")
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
  if not anchor or "cast" in shot or shot.get("no_anchor"):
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
    frame_kind: str = "first",
    prompt_override: str | None = None,
    reference_image_path: Path | None = None,
    reference_image_paths: list[Path] | None = None,
    seed_override: int | None = None,
    bypass_cache: bool = False,
) -> tuple[str, tuple[int, dict, Path] | None, str | None]:
  """Build a single keyframe workflow task. Returns (status_tag, task_tuple, fingerprint)."""
  sid = shot["shot_id"]
  is_tail = frame_kind == "tail"
  dst = keyframes_dir / (f"{sid:03d}_end.png" if is_tail else f"{sid:03d}.png")
  raw_prompt = str(
      prompt_override if prompt_override is not None
      else shot.get("keyframe_t2i_prompt") or ""
  ).strip()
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

  paths = list(reference_image_paths or ([] if reference_image_path is None else [reference_image_path]))
  effective_ref_sig = fingerprint(*(file_signature(p) for p in paths)) if reference_image_paths else (
      file_signature(reference_image_path) if reference_image_path else ref_sig)
  shot_ref = bool(paths or (ref_uploaded and "cast" not in shot and not shot.get("no_anchor")))
  if shot_ref:
    ref_prefix = (
        "Use <image1> as the opening frame of this shot; preserve its scene, subject identity, "
        "clothing and visual style while following the requested final-frame state. "
        if is_tail else
        "Use <image1> as the visual reference. Preserve the referenced subject's face, hair and outfit when present. "
    )
    if len(paths) > 1:
      ref_prefix += ("Additional reference images depict the approved people or scene. "
                     "Match their visual identity and setting, without replacing the primary composition. ")
    t2i_prompt = ref_prefix + t2i_prompt

  # 稳定种子仍包含 proj_neg，但断点续跑指纹排除 proj_neg，防止改全局负面词导致全片重渲
  cache_kind = "tailframe" if is_tail else "keyframe"
  seed = seed_override if seed_override is not None else stable_seed(
      cache_kind, mode, sid, t2i_prompt, anchor, proj_style, proj_neg, effective_ref_sig, wf_sig)
  fp = fingerprint(
      cache_kind, mode, sid, t2i_prompt, anchor, proj_style, effective_ref_sig, wf_sig, seed,
  )
  cache_key = f"tailframe_{sid}" if is_tail else f"keyframe_{sid}"
  if not bypass_cache and is_fresh(keyframes_dir, cache_key, fp, dst, force=sid in FORCE_SHOTS):
    return "skipped", None, fp

  wf = json.loads(json.dumps(base_wf))
  if shot_ref:
    uploaded = [upload_image(p) for p in paths] if paths else [ref_uploaded]
    images = {}
    for index, uploaded_ref in enumerate(uploaded, 1):
      ref_node = str(max(int(k) for k in wf if str(k).isdigit()) + 1)
      wf[ref_node] = {
          "class_type": "LoadImage",
          "inputs": {"image": uploaded_ref},
          "_meta": {"title": "首帧终点参考图" if is_tail else "已选参考图"},
      }
      images[f"image_{index}"] = [ref_node, 0]
    encoders = find_nodes(wf, "ref_image_text")
    if reference_image_paths and not encoders:
      raise RuntimeError("当前首帧工作流不支持参考图")
    for _key, node in encoders:
      node.setdefault("inputs", {})["images"] = images
      node["inputs"]["resolution"] = 1024
  for _key, node in find_nodes(wf, "text_encode"):
    meta_title = str(node.get("_meta", {}).get("title", "")).lower()
    if "neg" in meta_title:
      continue
    set_params(node, "prompt", t2i_prompt)
    if proj_neg:
      set_params(node, "negative", proj_neg)
  for node in wf.values():
    set_params(node, "seed", seed)
  set_output_prefix(wf, f"keyframe/{sid:03d}_end_" if is_tail else f"keyframe/{sid:03d}_")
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
  from .quality import enabled, render_frames
  if enabled(project):
    return render_frames(wf_path, project, shots, keyframes_dir, mode)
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

  if ref_path is not None and ref_path.is_file() and any("cast" not in s for s in shots):
    ref_uploaded = upload_image(ref_path)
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
        shot_ref = BASE_DIR / shot_ref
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


def render_tailframes(
    wf_path: Path,
    project: dict,
    shots: list,
    keyframes_dir: Path,
    mode: str = "comic",
):
  """Render cached end frames, using each shot's opening image as the reference."""
  from .quality import enabled, render_frames
  if enabled(project):
    return render_frames(wf_path, project, shots, keyframes_dir, mode, tail=True)
  if not wf_path.exists():
    print(f">>> 未检测到 {wf_path.name}，跳过尾帧生成。")
    return {int(s["shot_id"]): "failed" for s in shots}
  base_wf = load_json_tolerant(wf_path)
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
    for batch in batched(tasks):
      submissions.update(queue_prompts([(sid, wf) for sid, wf, _ in batch]))
    results = wait_for_all(submissions, timeout_sec=TASK_TIMEOUT_SEC)
    for sid, _wf, dst in tasks:
      result = results.get(sid) or {}
      if result.get("status") == "success" and _copy_images(result.get("history") or {}, dst):
        status[sid] = "success"
        record(keyframes_dir, f"tailframe_{sid}", fingerprints[sid])
        print(f"    已保存尾帧: {dst}")
      else:
        status[sid] = "failed"
        print(f"  [失败] 第 {sid:03d} 镜尾帧渲染失败：{result.get('error') or '未捕获到图像输出'}")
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


def _h3_fl2v_task_type() -> str:
  fallback = "fl2v — 首尾帧生视频(First-Last Frame)"
  try:
    with urllib.request.urlopen(
        f"{COMFY_URL}/object_info/MiniMaxH3Director", timeout=15) as resp:
      info = json.load(resp)["MiniMaxH3Director"]
    for label in info["input"]["required"]["task_type"][0]:
      if str(label).lower().startswith("fl2v"):
        return str(label)
  except Exception:
    pass
  return fallback


def _apply_fl2va_frames(wf: dict, first_name: str, last_name: str,
                        prompt: str, duration: float, task_type: str) -> bool:
  """Wire first and last image loaders into the H3 Director FL2VA group."""
  image_nodes = find_nodes(wf, "load_image")
  group_nodes = find_nodes(wf, "i2v_group")
  if len(image_nodes) < 2 or not group_nodes:
    return False
  first = next(
      ((key, node) for key, node in image_nodes
       if "首帧" in str(node.get("_meta", {}).get("title", ""))
       or "first frame" in str(node.get("_meta", {}).get("title", "")).lower()),
      image_nodes[0],
  )
  last = next(
      ((key, node) for key, node in image_nodes
       if key != first[0] and (
           "尾帧" in str(node.get("_meta", {}).get("title", ""))
           or "last frame" in str(node.get("_meta", {}).get("title", "")).lower()
       )),
      next((pair for pair in image_nodes if pair[0] != first[0]), None),
  )
  if last is None:
    return False
  first[1].setdefault("inputs", {})["image"] = first_name
  last[1].setdefault("inputs", {})["image"] = last_name
  for _gid, node in group_nodes:
    inputs = node.setdefault("inputs", {})
    if "first_frame" not in inputs or "last_frame" not in inputs:
      return False
    inputs["first_frame"] = [first[0], 0]
    inputs["last_frame"] = [last[0], 0]
    set_params(node, "prompt", prompt)
    set_params(node, "duration", duration)
  for _key, node in find_nodes(wf, "director"):
    inputs = node.setdefault("inputs", {})
    inputs["task_type"] = task_type
    timeline = inputs.get("timeline_data")
    if isinstance(timeline, str):
      try:
        data = json.loads(timeline)
        data["timelineMode"] = "fl2v"
        data.setdefault("global", {})["taskType"] = task_type
        data.setdefault("global", {})["prompt"] = prompt
        data["durationSec"] = round(duration, 3)
        inputs["timeline_data"] = json.dumps(data, ensure_ascii=False)
      except Exception:
        pass
  return True


def _pika_ref_item(image_name: str, index: int = 0) -> dict:
  return {
      "index": index, "imageFile": image_name, "fileName": "",
      "type": "input", "subfolder": "",
  }


def _pika_audio_item(audio_name: str, index: int = 0) -> dict:
  return {
      "index": index, "audioFile": audio_name, "fileName": "",
      "type": "input", "subfolder": "",
  }


def _slice_pika_audio_reference(audio_path: Path, offset: float,
                                duration: float) -> Path:
  """Create a temporary WAV excerpt for a single MV shot's Ref2VA audio."""
  handle = tempfile.NamedTemporaryFile(prefix="pika_ref_", suffix=".wav", delete=False)
  output = Path(handle.name)
  handle.close()
  try:
    run_ffmpeg([
        "-y", "-hide_banner", "-loglevel", "error", "-i", str(audio_path),
        "-ss", f"{max(0.0, offset):.3f}", "-t", f"{max(0.1, duration):.3f}",
        "-map", "0:a:0", "-vn", "-ar", "48000", "-ac", "2",
        "-c:a", "pcm_s16le", str(output),
    ], check=True)
    return output
  except Exception:
    output.unlink(missing_ok=True)
    raise


def _apply_pika_ref2va(wf: dict, image_name: str, audio_name: str | None,
                       prompt: str, frames: int, duration: float,
                       task_type: str, shot_id: int,
                       identity_image_name: str | None = None) -> bool:
  """Populate the Pika Director timeline with one shot's image/audio references."""
  directors = find_nodes(wf, "director")
  if not directors:
    return False
  for _node_id, node in directors:
    inputs = node.setdefault("inputs", {})
    raw = inputs.get("timeline_data")
    if not isinstance(raw, str):
      return False
    try:
      timeline = json.loads(raw)
    except (TypeError, ValueError):
      return False

    refs = []
    if identity_image_name:
      refs.append(_pika_ref_item(identity_image_name, len(refs)))
    refs.append(_pika_ref_item(image_name, len(refs)))
    ref_audios = [_pika_audio_item(audio_name)] if audio_name else []
    templates = timeline.get("segments") or []
    if not templates:
      return False
    segment = json.loads(json.dumps(templates[0]))
    segment.update({
        "id": f"sh_{shot_id:03d}",
        "start": 0,
        "length": frames,
        "frameCount": frames,
        "durationSec": duration,
        "prompt": prompt,
        "taskType": task_type,
        "refs": refs,
        "refAudios": ref_audios,
        "refVideos": [],
        "genImage": {"imageFile": "", "fileName": ""},
        "startImage": None,
        "endImage": None,
        "negativePrompt": "",
        "refImageSize": "1280",
    })
    timeline["segments"] = [segment]
    timeline["timelineMode"] = "prompt_batch"
    timeline["totalFrames"] = frames
    timeline["durationSec"] = duration
    timeline["frameRate"] = int(inputs.get("frame_rate") or FPS)
    timeline["width"] = int(inputs.get("width") or 480)
    timeline["height"] = int(inputs.get("height") or 864)
    timeline["refMaxSize"] = int(inputs.get("ref_max_size") or 864)
    timeline["shots"] = []
    timeline["keyframes"] = []
    timeline["videoClips"] = []
    global_data = timeline.setdefault("global", {})
    global_data["prompt"] = ""
    global_data["refs"] = []
    global_data["refAudios"] = []
    global_data["refVideos"] = []
    global_data["taskType"] = task_type
    timeline["output"] = timeline.get("output") or {}
    timeline["output"]["audioMode"] = "generate"

    workspace = timeline.setdefault("batchWorkspaces", {}).setdefault("r2v", {})
    workspace["selectedIndex"] = 0
    workspace["editMode"] = "segment"
    workspace["segments"] = [json.loads(json.dumps(segment))]
    workspace["runSelection"] = []
    common = workspace.setdefault("globalCommon", {})
    common["commonEnabled"] = False
    common["commonCollapsed"] = False
    common["prompt"] = ""
    common["refs"] = []
    common["refAudios"] = []
    common["refVideos"] = []

    inputs["task_type"] = task_type
    inputs["global_prompt"] = ""
    inputs["total_frames"] = frames
    inputs["timeline_data"] = json.dumps(timeline, ensure_ascii=False)
  return True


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
    video_mode: str = "i2va",
    reference_audio_path: Path | None = None,
    reference_audio_offset: float = 0.0,
    reference_audio_relation: str | dict = "reference",
):
  # 默认 False：两条受支持后端都不走 i2v+r2v 旁路（pika_ref2va 用参考
  # 音频驱动口型，fl2va 用 H3 原生对白），该旁路只为兼容旧调用签名保留。
  if audio_driven is None:
    audio_driven = False
  video_mode = str(video_mode).lower()
  if video_mode not in ("i2va", "fl2va", "pika_ref2va"):
    raise ValueError(f"不支持的 H3 视频模式：{video_mode}")
  fl2v_task_type = _h3_fl2v_task_type() if video_mode == "fl2va" else ""
  pika_task_type = _h3_r2v_task_type() if video_mode == "pika_ref2va" else ""
  base_wf = load_json_tolerant(wf_path)
  wf_sig = workflow_signature(wf_path)
  refine_sig = fingerprint(json.dumps(REFINE_CFG, sort_keys=True, ensure_ascii=False))
  status, tasks, fingerprints = {}, [], {}
  from .quality import CandidateStore, enabled as quality_enabled, save_history, wait_message, _valid_seed, context_id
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
        from .quality import _resolve_reference
        character_ref_path = _resolve_reference(quality_store.root, character_ref_path)
      else:
        character_ref_path = BASE_DIR / character_ref_path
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
      climax = shot.get("is_climax", False)
      refine_scope = str(REFINE_CFG.get("apply_to", "climax")).lower()
      refine_enabled = video_mode != "pika_ref2va" and bool(REFINE_CFG.get("enabled", True)) and (
          refine_scope == "all" or (refine_scope == "climax" and climax)
      )
      raw_prompt = shot["h3_motion_prompt"]
      proj = project or {}
      narration = str(shot.get("narration") or "").strip()
      voice_file = (
          matching_voice(out_dir / "tts", proj, shot)
          if narration and bool(proj.get("tts_enabled", True)) else None
      )
      speaker = str(shot.get("speaker") or "").strip()
      casting = resolve_shot_cast(proj, shot)
      voice_mode, onscreen_speaker, subject_visible = resolve_voice_mode(proj, shot, cast=casting)
      # Keep the declared primary identity (speaker if visible) separate from
      # the rest of the ensemble. Never substitute the project lead for a shot cast.
      shot_proj = casting.prompt_project(proj)
      raw_prompt = casting.motion_prompt(raw_prompt)
      fl2va = video_mode == "fl2va"
      pika_ref2va = video_mode == "pika_ref2va"
      shot_audio_offset = audio_offsets[idx] if idx < len(audio_offsets) else 0.0
      pika_audio_source = None
      if pika_ref2va:
        if reference_audio_path and reference_audio_path.is_file():
          pika_audio_source = reference_audio_path
        elif narration and voice_mode == "r2v" and voice_file is not None:
          pika_audio_source = voice_file
      use_pika_audio_ref = pika_ref2va and pika_audio_source is not None
      if (
          pika_ref2va and voice_mode == "r2v" and narration
          and bool(proj.get("tts_enabled", True))
          and reference_audio_path is None and pika_audio_source is None
      ):
        raise RuntimeError(f"第 {sid:03d} 镜缺少 TTS 音频，Pika 无法用它驱动口型")
      use_r2v = (
          not fl2va and not pika_ref2va and bool(audio_driven)
          and voice_file is not None and voice_mode == "r2v"
      )
      native_dialogue = fl2va and bool(narration) and voice_mode == "r2v" and subject_visible
      if native_dialogue and voice_file is not None:
        print(
            f"  -> 第 {sid:03d} 镜使用 H3 原生对白与口型；TTS 文件只作时长参考，不进入成片混音。"
        )
      elif voice_file is not None and not (use_r2v or use_pika_audio_ref):
        print(
            f"  [提示] 第 {sid:03d} 镜使用后期 TTS 配音（{speaker or '未标注'}），"
            "不驱动画面内口型。"
        )
      soundscape = proj.get("h3_soundscape") or DEFAULT_SOUNDSCAPE
      music = proj.get("h3_music") or DEFAULT_MUSIC
      composition = first_frame_clause(str(shot.get("keyframe_t2i_prompt") or ""))
      img_file = keyframes_dir / f"{sid:03d}.png"
      tail_file = keyframes_dir / f"{sid:03d}_end.png"
      img_sig = file_signature(img_file)
      tail_sig = file_signature(tail_file) if fl2va else ""
      if quality_store:
        from .quality import approved_opening, digest
        approved_opening(quality_store, proj, shot, img_file)
        if fl2va:
          chosen = quality_store.selected("tail", sid)
          if not chosen or not tail_file.is_file() or digest(tail_file) != chosen["sha256"]:
            raise ValueError(f"第 {sid:03d} 镜尾帧未选择或正式文件已变化")
      main_character_visible = (
          _is_anchor_shot(shot, character_anchor) if character_anchor
          else ("cast" not in shot and not bool(shot.get("no_anchor")))
      )
      if quality_store:
        from .quality import _uses_global_reference
        main_character_visible = _uses_global_reference(proj, shot)
      use_identity_reference = bool(
          pika_ref2va and subject_visible and main_character_visible
          and proj.get("pika_use_identity_reference", False)
          and identity_image_sig
          and identity_image_sig != img_sig
      )
      if quality_store and use_identity_reference and not quality_store.reference_approved(character_ref_path):
        raise ValueError("身份参考图尚未明确审核或内容已变化")
      effective_identity_sig = identity_image_sig if use_identity_reference else ""
      requested_frames = int(round(dur * FPS))
      target_frames = h3_frames_for_duration(dur, FPS)
      effective_duration = round(target_frames / FPS, 3)
      if fl2va:
        prompt = build_fl2va_prompt(
            raw_prompt, effective_duration, soundscape, music,
            style=str(proj.get("style_suffix") or ""),
            subject=casting.subject if subject_visible else "",
            narration=narration,
            speaker=speaker,
            emotion=str(shot.get("emotion_en") or shot.get("emotion") or ""),
            native_dialogue=native_dialogue,
        )
      elif pika_ref2va:
        relation = ("partially_copy" if reference_audio_path is None else
                    reference_audio_relation.get(sid, "partially_copy")
                    if isinstance(reference_audio_relation, dict) else reference_audio_relation)
        if relation == "fully_copy" and reference_audio_path is not None and target_frames != max(1, requested_frames):
          relation = "partially_copy"
        prompt = build_pika_ref2va_prompt(
            raw_prompt, shot_proj, soundscape, music,
            narration=narration,
            emotion=str(shot.get("emotion_en") or shot.get("emotion") or ""),
            speaker=speaker,
            onscreen_speaker=onscreen_speaker,
            subject_visible=subject_visible,
            composition=composition,
            duration=effective_duration,
            audio_reference=use_pika_audio_ref,
            # Only an exact final soundtrack window is a full copy. The MV
            # runner accounts for final-slot rounding, offset drift and EOF.
            audio_relation=relation,
            soundtrack_only=reference_audio_path is not None,
            sync_visible=voice_mode == "r2v",
            singing=reference_audio_path is not None and has_song_vocals(proj),
            identity_reference=use_identity_reference,
        )
      elif use_r2v:
        prompt = build_r2va_prompt(
            raw_prompt, shot_proj, soundscape, music,
            narration=narration,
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
            subject=casting.subject if subject_visible else "",
            composition=composition,
        )
      if pika_ref2va and not img_file.is_file():
        raise RuntimeError(f"缺少 Pika Ref2VA 参考图：{img_file.name}，请先完成关键帧阶段")
      if fl2va and not tail_file.is_file():
        raise RuntimeError(f"缺少 FL2VA 尾帧：{tail_file.name}，请先完成尾帧阶段")
      if fl2va and not img_file.is_file():
        raise RuntimeError(f"缺少 FL2VA 首帧：{img_file.name}，请先完成首帧阶段")
      # r2v 镜必须保证视频时长 >= 音频时长，否则口型会在音频结束前提前收束；
      # 统一用向上吸附，多余帧由 concat_video_segments 端 tpad 截断/定格补齐，
      # 绝不让 H3 渲染出的帧数低于音频帧数。
      voice_sig = (
          file_signature(voice_file) if use_r2v and voice_file is not None else
          fingerprint(
              file_signature(pika_audio_source),
              round(shot_audio_offset, 3) if pika_audio_source == reference_audio_path else 0,
              effective_duration,
          ) if use_pika_audio_ref and pika_audio_source is not None else ""
      )
      audio_ref_offset = (
          shot_audio_offset
          if use_pika_audio_ref and pika_audio_source == reference_audio_path else 0.0
      )
      seed = stable_seed(
          "video", sid, video_mode, prompt, dur, wf_sig, img_sig,
          effective_identity_sig, tail_sig,
          refine_sig, refine_enabled, voice_sig, use_r2v, native_dialogue,
          use_pika_audio_ref, audio_ref_offset, target_frames,
      )
      fp = fingerprint(
          "video", sid, video_mode, prompt, dur, wf_sig, img_sig,
          effective_identity_sig, tail_sig,
          refine_sig, refine_enabled, seed, voice_sig, use_r2v,
          use_pika_audio_ref, audio_ref_offset, native_dialogue, target_frames,
      )
      quality_plans = []
      quality_params = {"prompt": prompt, "duration": dur, "effective_frames": target_frames,
                        "workflow": wf_sig, "image": img_sig, "tail": tail_sig,
                        "identity": effective_identity_sig, "audio": voice_sig, "mode": video_mode,
                        "refine": refine_sig, "input_fingerprint": fp}
      if quality_store:
        raw_seed = (shot.get("quality_seeds") or {}).get("video")
        base_seed = _valid_seed(raw_seed) if raw_seed is not None else stable_seed("quality-video", sid)
        row, quality_plans = quality_store.plan("video", sid, context_id(fp, base_seed), base_seed)
        if row:
          quality_store.promote(row, dst, out_dir / "review" / "videos" / f"{sid:03d}.ok")
          status[sid] = "skipped"
          continue
        quality_pending.add(sid)
        if not quality_plans:
          status[sid] = "pending"
          continue
      elif is_fresh(out_dir, f"video_{sid}", fp, dst, force=sid in FORCE_SHOTS):
        print(f"  -> 第 {sid:03d} 镜{label}已存在且输入未变，自动跳过（支持单镜删除重做）。")
        status[sid] = "skipped"
        continue

      uploaded_img_name = upload_image(img_file) if img_file.exists() else None
      uploaded_tail_name = upload_image(tail_file) if fl2va else None
      if use_identity_reference and identity_image_name is None and character_ref_path:
        identity_image_name = upload_image(character_ref_path)
      wf = json.loads(json.dumps(base_wf))
      if requested_frames > H3_MAX_FRAMES:
        print(
            f"  [提示] 第 {sid:03d} 镜请求 {dur:.2f}s（{requested_frames} 帧），"
            f"超过 H3 训练上限 15s / {H3_MAX_FRAMES} 帧，已按上限渲染；请拆镜或缩短旁白。"
        )
      if fl2va:
        converted = _apply_fl2va_frames(
            wf, uploaded_img_name or "", uploaded_tail_name or "", prompt,
            effective_duration, fl2v_task_type,
        )
        if not converted:
          raise RuntimeError("H3 FL2VA 改造失败：工作流需包含首尾帧 LoadImage 与 i2v 组节点")
      elif pika_ref2va:
        uploaded_voice = None
        if use_pika_audio_ref and pika_audio_source is not None:
          if pika_audio_source == reference_audio_path:
            audio_excerpt = _slice_pika_audio_reference(
                pika_audio_source, shot_audio_offset, effective_duration
            )
            try:
              uploaded_voice = upload_audio(audio_excerpt)
            finally:
              audio_excerpt.unlink(missing_ok=True)
          else:
            uploaded_voice = upload_audio(pika_audio_source)
        converted = _apply_pika_ref2va(
            wf, uploaded_img_name or "", uploaded_voice, prompt,
            target_frames, round(target_frames / FPS, 3),
            pika_task_type or "r2v — 参考主体生视频(Reference to Video)", sid,
            identity_image_name=(identity_image_name if use_identity_reference else None),
        )
        if not converted:
          raise RuntimeError("Pika Ref2VA 工作流改造失败：需包含 MiniMaxH3Director 与时间线段模板")
      elif use_r2v:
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
        set_params(node, "frames", target_frames)
        if isinstance(inputs.get("timeline_data"), str):
          try:
            tl = json.loads(inputs["timeline_data"])
            tl["totalFrames"] = target_frames
            tl["durationSec"] = round(target_frames / FPS, 3)
            inputs["timeline_data"] = json.dumps(tl)
          except Exception:
            pass
        if not pika_ref2va:
          set_params(node, "prompt", prompt)
      for _k, node in find_nodes(wf, "i2v_group"):
        set_params(node, "prompt", prompt)
        set_params(node, "duration", round(target_frames / FPS, 3))

      tag = (
          f"{dur:.2f}s | 渲染 {target_frames} 帧"
          + (
              " | fl2va 首尾帧过渡（画内对白由 H3 原生生成）" if fl2va
              else " | Pika Ref2VA 参考图 + 音频口型参考" if pika_ref2va and use_pika_audio_ref
              else " | Pika Ref2VA 参考图生成" if pika_ref2va
              else " | r2v 音画联合（TTS 驱动口型）" if use_r2v
              else " | i2v 首帧直出"
          )
          + (
              f" | latent_upscale 精修（{refine_scope}）" if refine_enabled
              else " | LCM 6步直出" if pika_ref2va
              else " | 2步极速直出"
          )
      )
      print(f"  已准备第 {sid:03d} 镜{label}工作流 [{tag}]")
      if quality_store:
        import time
        for spec in quality_plans:
          variant = json.loads(json.dumps(wf))
          for _k, node in find_nodes(variant, "director"):
            set_params(node, "seed", spec["seed"])
          key = f"video-{sid}-{spec['attempt']}-{spec['slot']}"
          set_output_prefix(variant, f"quality/{key}_{time.time_ns()}_")
          tasks.append((key, variant, dst))
          quality_jobs[key] = (sid, spec, quality_params)
      else:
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
    for key, _wf, dst in tasks:
      result = results.get(key) or {}
      if quality_store:
        sid, spec, params = quality_jobs[key]
        try:
          rows = save_history(quality_store, "video", sid, spec,
                              result.get("history") or {}, COMFY_OUTPUT_DIR, params) if result.get("status") == "success" else []
          if not rows:
            raise RuntimeError(result.get("error") or "无有效候选视频")
          if status.get(sid) != "failed":
            status[sid] = "pending"
        except Exception as exc:
          status[sid] = "failed"
          print(f"  [失败] 第 {sid:03d} 镜视频候选：{exc}")
        continue
      sid = key
      if result.get("status") == "success" and _copy_videos(result.get("history") or {}, dst):
        status[sid] = "success"
        record(out_dir, f"video_{sid}", fingerprints[sid])
        print(f"    已保存视频: {dst}")
      else:
        status[sid] = "failed"
        print(
            f"  [失败] 第 {sid:03d} 镜{label}渲染失败：{result.get('error') or '未捕获到视频输出，请检查工作流末尾保存节点'}"
        )
  if quality_store and quality_pending and "failed" not in status.values():
    raise wait_message("video", quality_pending.intersection(critical) or quality_pending)
  return status
