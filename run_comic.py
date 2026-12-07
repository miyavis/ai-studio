import asyncio
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

# ================= 配置区（自动读取 config.json，不再写死路径） =================
BASE_DIR = Path(__file__).resolve().parent

def _load_cfg() -> dict:
  p = BASE_DIR / "config.json"
  if not p.exists():
    return {}
  try:
    return json.loads(p.read_text(encoding="utf-8-sig"))
  except Exception:
    print("  [提示] config.json 解析失败，改用默认值 / 自动探测")
    return {}

CFG = _load_cfg()

def _detect_python() -> str:
  cand = CFG.get("aki_python") or os.environ.get("COMFY_PYTHON") or ""
  if cand and Path(cand).exists():
    return cand
  for drv in ("E", "D", "C", "F", "G"):
    root = Path(f"{drv}:\\")
    if not root.exists():
      continue
    for d in root.glob("ComfyUI-aki*"):
      exe = d / "python" / "python.exe"
      if exe.exists():
        return str(exe)
  return ""

def _derive_output(py_path: str) -> Path:
  if py_path:
    return Path(py_path).resolve().parent.parent / "ComfyUI" / "output"
  return BASE_DIR

COMFY_URL = os.environ.get("COMFY_URL") or CFG.get("comfy_url") or "http://127.0.0.1:8188"
COMFY_OUTPUT_DIR = (
    Path(CFG["comfy_output"])
    if CFG.get("comfy_output")
    else _derive_output(_detect_python())
)
FPS = int(CFG.get("fps") or 24)
REFINE_CFG = CFG.get("refine") or {}

# Qwen3-TTS VoiceDesign 角色声音设计库：(自然语言音色指令, 专属固定种子)
QWEN3_VOICE_DESIGN = {
    "旁白": ("成熟稳重的男声旁白，吐字清晰，富有故事感与悬念张力，语速适中偏快", 1008601),
    "narrator": ("成熟稳重的男声旁白，吐字清晰，富有故事感与悬念张力，语速适中偏快", 1008601),
    "男主": ("年轻冷峻的青年男声，低沉富有磁性，语气果断冷静，带有强者的压迫感", 1008602),
    "male_lead": ("年轻冷峻的青年男声，低沉富有磁性，语气果断冷静，带有强者的压迫感", 1008602),
    "女主": ("清亮甜美的年轻女声，音色干净通透，情感细腻自然，富有表现力", 1008603),
    "female_lead": ("清亮甜美的年轻女声，音色干净通透，情感细腻自然，富有表现力", 1008603),
    "反派": ("阴鸷低沉的成年男声，语气傲慢嚣张且带有狠辣感，极具戏剧冲突", 1008604),
    "villain": ("阴鸷低沉的成年男声，语气傲慢嚣张且带有狠辣感，极具戏剧冲突", 1008604),
    "萝莉": ("清脆灵动的小女孩童声，天真烂漫，音色清澈如天籁", 1008605),
    "girl": ("清脆灵动的小女孩童声，天真烂漫，音色清澈如天籁", 1008605),
    "老者": ("苍老深沉的老者男声，声音沙哑厚重，充满岁月沧桑与威严感", 1008606),
    "elder": ("苍老深沉的老者男声，声音沙哑厚重，充满岁月沧桑与威严感", 1008606),
}

# Edge-TTS 兜底音色库（当本地 Qwen3-TTS 不可用时自动无缝切换）
EDGE_VOICE_MAP = {
    "旁白": ("zh-CN-YunxiNeural", "+12%", "+0Hz"),
    "narrator": ("zh-CN-YunxiNeural", "+12%", "+0Hz"),
    "男主": ("zh-CN-YunjianNeural", "+12%", "-2Hz"),
    "male_lead": ("zh-CN-YunjianNeural", "+12%", "-2Hz"),
    "女主": ("zh-CN-XiaoxiaoNeural", "+12%", "+0Hz"),
    "female_lead": ("zh-CN-XiaoxiaoNeural", "+12%", "+0Hz"),
    "反派": ("zh-CN-YunyangNeural", "+8%", "-4Hz"),
    "villain": ("zh-CN-YunyangNeural", "+8%", "-4Hz"),
    "萝莉": ("zh-CN-XiaoyiNeural", "+15%", "+4Hz"),
    "girl": ("zh-CN-XiaoyiNeural", "+15%", "+4Hz"),
    "老者": ("zh-CN-YunzeNeural", "+5%", "-5Hz"),
    "elder": ("zh-CN-YunzeNeural", "+5%", "-5Hz"),
}
# ==============================================================================

ACESTEP_WF_PATH = BASE_DIR / "workflows" / "acestep_api.json"
TTS_QWEN3_WF_PATH = BASE_DIR / "workflows" / "tts_qwen3_api.json"
T2I_WF_PATH = BASE_DIR / "workflows" / "t2i_comic_api.json"
H3_WF_PATH = BASE_DIR / "workflows" / "h3_api.json"
COMIC_ROOT = BASE_DIR / "projects" / "comic"

def load_json_tolerant(path: Path) -> dict:
  raw = path.read_text(encoding="utf-8-sig")
  try:
    return json.loads(raw)
  except json.JSONDecodeError:
    cleaned = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
      return json.loads(cleaned)
    except json.JSONDecodeError as e:
      raise ValueError(
          f"JSON 语法解析失败（第 {e.lineno} 行第 {e.colno} 列）：{e.msg}\n"
          "请检查豆包生成的 project.json 是否包含未转义的英文双引号或缺失括号。"
      ) from e

def resolve_target_dir() -> Path:
  if len(sys.argv) > 1:
    p = Path(sys.argv[1]).resolve()
    if p.is_file() and p.name == "project.json":
      return p.parent
    if p.is_dir() and (p / "project.json").exists():
      return p
    raise FileNotFoundError(f"拖入的路径中未找到 project.json: {p}")

  COMIC_ROOT.mkdir(parents=True, exist_ok=True)
  candidates = list(COMIC_ROOT.rglob("project.json"))
  if not candidates:
    raise FileNotFoundError(
        "未在 projects/comic/ 下找到任何 project.json！\n"
        "请先建立目录（如 projects\\comic\\漫剧名\\第1集\\project.json）后再运行。"
    )
  latest_json = max(candidates, key=lambda f: f.stat().st_mtime)
  return latest_json.parent

def free_vram():
  try:
    data = json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8")
    req = urllib.request.Request(
        f"{COMFY_URL}/free", data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
      resp.read()
    time.sleep(1)
  except Exception as e:
    print(f"  [提示] 释放缓存返回: {e}")

def upload_image(img_path: Path) -> str:
  boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
  data = [
      f"--{boundary}".encode(),
      (
          'Content-Disposition: form-data; name="image";'
          f' filename="{img_path.name}"'
      ).encode(),
      b"Content-Type: image/png\r\n",
      img_path.read_bytes(),
      f"--{boundary}--\r\n".encode(),
  ]
  body = b"\r\n".join(data)
  req = urllib.request.Request(
      f"{COMFY_URL}/upload/image",
      data=body,
      headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
  )
  with urllib.request.urlopen(req, timeout=30) as resp:
    return json.loads(resp.read().decode("utf-8"))["name"]

def queue_prompt(wf: dict) -> str:
  data = json.dumps({"prompt": wf}).encode("utf-8")
  req = urllib.request.Request(
      f"{COMFY_URL}/prompt", data=data, headers={"Content-Type": "application/json"}
  )
  with urllib.request.urlopen(req, timeout=30) as resp:
    return json.loads(resp.read().decode("utf-8"))["prompt_id"]

def wait_for_completion(prompt_id: str, timeout_sec: int = 1200) -> dict:
  start_t = time.time()
  while True:
    if time.time() - start_t > timeout_sec:
      raise TimeoutError(f"ComfyUI 任务 {prompt_id} 超时（>{timeout_sec}s），请检查显存或后台日志。")
    with urllib.request.urlopen(f"{COMFY_URL}/history/{prompt_id}", timeout=15) as resp:
      history = json.loads(resp.read().decode("utf-8"))
      if prompt_id in history:
        item = history[prompt_id]
        status = item.get("status", {})
        if status.get("status_str") == "error":
          msgs = status.get("messages", [])
          raise RuntimeError(f"ComfyUI 节点执行报错: {msgs}")
        return item
    time.sleep(2)

def _ffmpeg_bin() -> str:
  try:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()
  except Exception:
    return shutil.which("ffmpeg") or ""

def _dur(p: Path) -> float:
  ff = _ffmpeg_bin()
  if not ff or not Path(p).exists():
    return 0.0
  r = subprocess.run([ff, "-i", str(p)], capture_output=True, text=True, errors="ignore")
  m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr or "")
  if not m:
    return 0.0
  h, mi, s = m.groups()
  return int(h) * 3600 + int(mi) * 60 + float(s)

# ==================== 阶段 1：生成纯器乐 BGM ====================
def step1_generate_bgm(music_cfg: dict, out_dir: Path):
  if list(out_dir.glob("bgm.*")):
    print(">>> 检测到已存在配乐文件 bgm.*，跳过重复生成（如需重做请先删除）。")
    return
  if not ACESTEP_WF_PATH.exists():
    print(">>> 未检测到 workflows/acestep_api.json，跳过自动配乐。")
    return
  print("\n================ [阶段 1/5] 自动生成漫剧纯器乐配乐 ================")
  wf = load_json_tolerant(ACESTEP_WF_PATH)
  raw_tags = music_cfg.get("tags", "cinematic background score, dramatic atmosphere")
  tags = f"{raw_tags}, instrumental only, no vocals, no singing"
  lyrics = "[inst]"
  duration = float(music_cfg.get("duration", 150))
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
        inputs["duration"] = duration
      if "seconds" in inputs:
        inputs["seconds"] = duration
      if "generate_audio_codes" in inputs:
        inputs["generate_audio_codes"] = False
      if "bpm" in inputs and music_cfg.get("bpm"):
        inputs["bpm"] = int(music_cfg["bpm"])
      if "keyscale" in inputs and music_cfg.get("keyscale"):
        inputs["keyscale"] = music_cfg["keyscale"]
    if "seed" in inputs:
      inputs["seed"] = seed

  pid = queue_prompt(wf)
  hist = wait_for_completion(pid)
  copied = False
  for out in hist.get("outputs", {}).values():
    for a in out.get("audio") or out.get("audios") or []:
      src = COMFY_OUTPUT_DIR / a.get("subfolder", "") / a["filename"]
      ext = src.suffix or ".wav"
      dst = out_dir / f"bgm{ext}"
      if src.exists():
        shutil.copy2(src, dst)
        print(f"  -> 漫剧配乐已保存至: {dst}")
        copied = True
  if not copied:
    print(
        "  [警告] 未捕获到音频输出！请检查 COMFY_OUTPUT_DIR 路径是否正确，以及工作流末尾是否使用了 SaveAudio 节点。"
    )
  free_vram()

# ==================== 阶段 2：多角色配音（优先本地 Qwen3-TTS，Edge-TTS 兜底） ====================
def _normalize_speaker_key(speaker: str) -> str:
  spk = (speaker or "旁白").strip()
  if spk in QWEN3_VOICE_DESIGN:
    return spk
  if any(k in spk for k in ("萝莉", "小女孩", "少女", "萌妹", "妹妹")):
    return "萝莉"
  if any(k in spk for k in ("女", "姐", "娘", "公主", "皇后", "太太")):
    return "女主"
  if any(k in spk for k in ("反派", "魔", "恶", "BOSS", "boss", "混混")):
    return "反派"
  if any(k in spk for k in ("老", "爷", "师父", "长老", "系统")):
    return "老者"
  if any(k in spk for k in ("男主", "少爷", "殿下", "将军", "战神")):
    return "男主"
  return "旁白"

def _resolve_qwen3_design(speaker: str, emotion: str, custom_design: dict, base_seed: int) -> tuple:
  key = _normalize_speaker_key(speaker)
  default_inst, offset = QWEN3_VOICE_DESIGN[key]
  inst = custom_design.get(speaker) or custom_design.get(key) or default_inst
  if emotion:
    inst = f"{inst}，当前语气情绪：{emotion}"
  return inst, base_seed + offset

def _qwen3_tts_single(base_wf: dict, text: str, instruct: str, seed: int, dst: Path):
  """调用 ComfyUI Qwen3-TTS VoiceDesign 生成单句高质量情绪配音。"""
  wf = json.loads(json.dumps(base_wf))
  for node in wf.values():
    ctype = node.get("class_type", "")
    inputs = node.get("inputs", {})
    if ctype == "Qwen3VoiceDesign":
      inputs["seed"] = int(seed)
      inputs["language"] = "Chinese"
      # 兼容直连字符串或上游 CR Text 节点
      t_ref = inputs.get("text")
      if isinstance(t_ref, list) and str(t_ref[0]) in wf:
        wf[str(t_ref[0])].setdefault("inputs", {})["text"] = text
      else:
        inputs["text"] = text
      i_ref = inputs.get("instruct")
      if isinstance(i_ref, list) and str(i_ref[0]) in wf:
        wf[str(i_ref[0])].setdefault("inputs", {})["text"] = instruct
      else:
        inputs["instruct"] = instruct
    if "SaveAudio" in ctype and "filename_prefix" in inputs:
      inputs["filename_prefix"] = f"audio/tts_{dst.stem}"

  pid = queue_prompt(wf)
  hist = wait_for_completion(pid)
  for out in hist.get("outputs", {}).values():
    for a in out.get("audio") or out.get("audios") or []:
      src = COMFY_OUTPUT_DIR / a.get("subfolder", "") / a["filename"]
      if src.exists():
        shutil.copy2(src, dst)
        return
  raise RuntimeError("Qwen3-TTS 未捕获到音频输出")

def _ensure_edge_tts():
  try:
    import edge_tts  # noqa: F401
    return True
  except ImportError:
    print("  [环境准备] 检测到未安装 edge-tts，正在自动安装（备用配音库）...")
    try:
      subprocess.run(
          [sys.executable, "-m", "pip", "install", "-q", "edge-tts"],
          check=True,
      )
      import edge_tts  # noqa: F401
      return True
    except Exception as e:
      print(f"  [警告] edge-tts 自动安装失败：{e}")
      return False

def _resolve_edge_voice(speaker: str, custom_map: dict) -> tuple:
  spk = (speaker or "旁白").strip()
  if spk in custom_map:
    val = custom_map[spk]
    if isinstance(val, str):
      return (val, "+12%", "+0Hz")
    if isinstance(val, (list, tuple)) and len(val) >= 1:
      return (val[0], val[1] if len(val) > 1 else "+12%", val[2] if len(val) > 2 else "+0Hz")
  key = _normalize_speaker_key(spk)
  return EDGE_VOICE_MAP[key]

async def _edge_tts_single_async(text: str, voice: str, rate: str, pitch: str, dst: Path):
  import edge_tts
  for attempt in range(3):
    try:
      comm = edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch)
      await comm.save(str(dst))
      if dst.exists() and dst.stat().st_size > 200:
        return
    except Exception:
      if attempt == 2:
        raise
      await asyncio.sleep(1.2 * (attempt + 1))

def _find_voice_file(tts_dir: Path, sid: int) -> Path:
  for ext in (".flac", ".wav", ".mp3"):
    p = tts_dir / f"voice_{sid:03d}{ext}"
    if p.exists() and p.stat().st_size > 200:
      return p
  return None

def step1b_generate_voices(project: dict, shots: list, out_dir: Path) -> list:
  """优先使用本地 ComfyUI Qwen3-TTS VoiceDesign 配音，失败或缺失工作流时无缝退回 Edge-TTS。"""
  base_durations = [float(s.get("duration", 5.0)) for s in shots]
  if not project.get("tts_enabled", True):
    print(">>> 已按 project.json 设定跳过自动配音（tts_enabled=false）。")
    return base_durations

  has_text = any((s.get("narration") or "").strip() for s in shots)
  if not has_text:
    return base_durations

  use_qwen3 = TTS_QWEN3_WF_PATH.exists() and str(project.get("tts_engine", "qwen3")).lower() != "edge"
  qwen3_wf = load_json_tolerant(TTS_QWEN3_WF_PATH) if use_qwen3 else None
  engine_label = "本地 Qwen3-TTS VoiceDesign" if use_qwen3 else "云端 Edge-TTS"

  print(f"\n================ [阶段 2/5] 多角色 AI 自动配音（引擎：{engine_label}） ================")
  tts_dir = out_dir / "tts"
  tts_dir.mkdir(exist_ok=True)
  custom_qwen_design = project.get("voice_design") or {}
  custom_edge_map = project.get("voice_map") or {}
  ep_base_seed = int(project.get("voice_seed") or 880000)
  aligned_durations = []
  used_qwen3_gpu = False

  for shot in shots:
    sid = shot["shot_id"]
    raw_text = (shot.get("narration") or "").strip()
    orig_dur = float(shot.get("duration", 5.0))
    if not raw_text:
      aligned_durations.append(orig_dur)
      continue

    speaker = (shot.get("speaker") or "").strip()
    emotion = (shot.get("emotion") or "").strip()
    clean_text = raw_text
    m = re.match(r"^([^\s：:]{1,8})[：:]\s*(.+)$", raw_text)
    if m and not speaker:
      speaker = m.group(1)
      clean_text = m.group(2)

    existing = _find_voice_file(tts_dir, sid)
    if existing:
      print(f"  -> 第 {sid:03d} 镜配音已存在（{existing.name}），自动跳过。")
      audio_file = existing
    else:
      audio_file = None
      if use_qwen3 and qwen3_wf:
        inst, spk_seed = _resolve_qwen3_design(speaker, emotion, custom_qwen_design, ep_base_seed)
        dst_flac = tts_dir / f"voice_{sid:03d}.flac"
        print(f"  正在本地合成第 {sid:03d} 镜 [{speaker or '旁白'} | {inst[:18]}...]: {clean_text}")
        try:
          _qwen3_tts_single(qwen3_wf, clean_text, inst, spk_seed, dst_flac)
          audio_file = dst_flac
          used_qwen3_gpu = True
        except Exception as e:
          print(f"  [提示] 第 {sid:03d} 镜 Qwen3-TTS 失败（{e}），自动切换 Edge-TTS 兜底...")

      if audio_file is None and _ensure_edge_tts():
        voice, rate, pitch = _resolve_edge_voice(speaker, custom_edge_map)
        dst_mp3 = tts_dir / f"voice_{sid:03d}.mp3"
        print(f"  正在云端合成第 {sid:03d} 镜 [{speaker or '旁白'} -> {voice}]: {clean_text}")
        try:
          asyncio.run(_edge_tts_single_async(clean_text, voice, rate, pitch, dst_mp3))
          audio_file = dst_mp3
        except Exception as e:
          print(f"  [警告] 第 {sid:03d} 镜配音失败（{e}），保留原镜头时长 {orig_dur:.2f}s")
          aligned_durations.append(orig_dur)
          continue

    if audio_file and audio_file.exists():
      v_dur = _dur(audio_file)
      need_dur = max(orig_dur, round(v_dur + 0.35, 2))
      if need_dur > orig_dur + 0.1:
        print(f"    [音画对轴] 第 {sid:03d} 镜配音长 {v_dur:.2f}s，镜头时长自动延展: {orig_dur:.2f}s -> {need_dur:.2f}s")
      aligned_durations.append(need_dur)
    else:
      aligned_durations.append(orig_dur)

  if used_qwen3_gpu:
    print("  -> 全集 Qwen3-TTS 配音完成，正在释放语音模型显存...")
    free_vram()

  return aligned_durations

# ==================== 阶段 3：批量绘首帧 ====================
def step2_generate_keyframes(
    project: dict, shots: list, character_anchor: str, keyframes_dir: Path
):
  if not T2I_WF_PATH.exists():
    print(">>> 未检测到 workflows/t2i_comic_api.json，跳过首帧生成。")
    return
  print(
      "\n================ [阶段 3/5] 批量绘制"
      f" {len(shots)} 张竖屏首帧定妆图 ================"
  )
  base_wf = load_json_tolerant(T2I_WF_PATH)
  style_seed = random.randint(1, 2**32 - 1)
  proj_style = project.get("style_suffix", "")
  proj_neg = project.get("negative_prompt", "")

  for shot in shots:
    sid = shot["shot_id"]
    dst = keyframes_dir / f"{sid:03d}.png"
    if dst.exists():
      print(f"  -> 第 {sid:03d} 镜首帧已存在，自动跳过。")
      continue

    raw_prompt = shot.get("keyframe_t2i_prompt", "")
    empty_scene = any(k in raw_prompt.lower() for k in ("nobody", "no people", "empty room", "empty shot"))
    use_anchor = bool(
        character_anchor
        and not empty_scene
        and not shot.get("no_anchor")
        and character_anchor.lower() not in raw_prompt.lower()
    )
    body = f"{raw_prompt}, {proj_style}" if proj_style else raw_prompt
    t2i_prompt = (
        f"{character_anchor}, {body}"
        if use_anchor else body
    )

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

    print(f"  正在绘制第 {sid:03d} 镜竖屏首帧...")
    pid = queue_prompt(wf)
    hist = wait_for_completion(pid)
    for out in hist.get("outputs", {}).values():
      for img in out.get("images") or []:
        src = COMFY_OUTPUT_DIR / img.get("subfolder", "") / img["filename"]
        if src.exists():
          shutil.copy2(src, dst)
          print(f"    已保存首帧: {dst}")
  free_vram()

def _srt_time(seconds: float) -> str:
  ms = int(round(seconds * 1000))
  h, ms = divmod(ms, 3600000)
  m, ms = divmod(ms, 60000)
  s, ms = divmod(ms, 1000)
  return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def _write_comic_subtitles(shots: list, durations: list, out_dir: Path):
  subtitles = []
  srt_lines = []
  tts_dir = out_dir / "tts"
  t, idx = 0.0, 1
  for i, shot in enumerate(shots):
    dur = float(durations[i]) if i < len(durations) else float(shot.get("duration", 5))
    raw_text = (shot.get("narration") or "").strip()
    clean_text = re.sub(r"^[^\s：:]{1,8}[：:]\s*", "", raw_text)
    subtitles.append(clean_text)
    if clean_text:
      v_path = _find_voice_file(tts_dir, shot["shot_id"])
      sub_dur = min(dur, _dur(v_path) + 0.15) if v_path else dur
      srt_lines += [str(idx), f"{_srt_time(t)} --> {_srt_time(t + max(0.5, sub_dur))}", clean_text, ""]
      idx += 1
    t += dur
  (out_dir / "字幕台词.txt").write_text("\n".join(subtitles), encoding="utf-8")
  (out_dir / "字幕.srt").write_text("\n".join(srt_lines), encoding="utf-8")

# ==================== 阶段 4：批量渲染 H3 视频 ====================
def step3_generate_videos(shots: list, durations: list, keyframes_dir: Path, out_dir: Path):
  print(
      "\n================ [阶段 4/5] 批量渲染"
      f" {len(shots)} 段漫剧视频 ================"
  )
  base_wf = load_json_tolerant(H3_WF_PATH)

  for idx, shot in enumerate(shots):
    sid = shot["shot_id"]
    dst = out_dir / f"shot_{sid:03d}.mp4"
    if dst.exists():
      print(f"  -> 第 {sid:03d} 镜视频已存在，自动跳过（支持单镜删除重做）。")
      continue

    climax = shot.get("is_climax", False)
    refine_enabled = bool(REFINE_CFG.get("enabled", True)) and climax
    prompt = shot["h3_motion_prompt"]
    img_file = keyframes_dir / f"{sid:03d}.png"
    uploaded_img_name = upload_image(img_file) if img_file.exists() else None

    wf = json.loads(json.dumps(base_wf))
    seed = random.randint(1, 2**32 - 1)
    dur = float(durations[idx]) if idx < len(durations) else float(shot.get("duration", 5))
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
    print(f"  正在渲染第 {sid:03d} 镜漫剧视频 [{tag}]...")
    pid = queue_prompt(wf)
    hist = wait_for_completion(pid)

    copied = False
    for out in hist.get("outputs", {}).values():
      for v in (out.get("videos") or out.get("gifs") or out.get("images") or []):
        fname = str(v.get("filename", ""))
        if not fname.lower().endswith((".mp4", ".webm", ".mov", ".mkv")):
          continue
        src = COMFY_OUTPUT_DIR / v.get("subfolder", "") / fname
        if src.exists():
          shutil.copy2(src, dst)
          print(f"    已保存视频: {dst}")
          copied = True
    if not copied:
      print(
          f"  [警告] 第 {sid:03d} 镜未捕获到视频输出！请检查 H3 工作流末尾是否使用 SaveVideo / VHS_VideoCombine。"
      )

  _write_comic_subtitles(shots, durations, out_dir)

# ==================== 阶段 5：音画合成 + 混音 + 硬字幕烧录 ====================
def _build_full_voice_track(shots: list, frames_all: list, out_dir: Path, tmp: Path) -> Path:
  """按每镜精确帧时长生成完整对白音轨（兼容 .flac/.wav/.mp3，无台词处补静音）。"""
  ff = _ffmpeg_bin()
  tts_dir = out_dir / "tts"
  if not tts_dir.exists() or not list(tts_dir.glob("voice_*.*")):
    return None

  seg_wavs = []
  for i, s in enumerate(shots):
    sid = s["shot_id"]
    slot_sec = frames_all[i] / FPS
    v_audio = _find_voice_file(tts_dir, sid)
    seg_wav = tmp / f"v{i:03d}.wav"
    if v_audio:
      subprocess.run(
          [
              ff, "-y", "-hide_banner", "-loglevel", "error",
              "-i", str(v_audio),
              "-af", f"apad=whole_dur={slot_sec:.6f}",
              "-t", f"{slot_sec:.6f}",
              "-ar", "48000", "-ac", "2", str(seg_wav),
          ],
          check=True,
      )
    else:
      subprocess.run(
          [
              ff, "-y", "-hide_banner", "-loglevel", "error",
              "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
              "-t", f"{slot_sec:.6f}",
              "-ar", "48000", "-ac", "2", str(seg_wav),
          ],
          check=True,
      )
    seg_wavs.append(f"file '{seg_wav.as_posix()}'")

  vlist = tmp / "vlist.txt"
  vlist.write_text("\n".join(seg_wavs), encoding="utf-8")
  full_voice = tmp / "full_voice.wav"
  subprocess.run(
      [
          ff, "-y", "-hide_banner", "-loglevel", "error",
          "-f", "concat", "-safe", "0", "-i", str(vlist),
          "-c:a", "pcm_s16le", str(full_voice),
      ],
      check=True,
  )
  return full_voice

def step4_compose(project: dict, shots: list, durations: list, out_dir: Path):
  """分段精确对齐 + 多角色人声与 BGM 混音 + 竖屏底部防遮挡硬字幕烧录。"""
  ff = _ffmpeg_bin()
  if not ff:
    print(">>> 未找到 ffmpeg，跳过自动合成（可在剪映手动拼接）")
    return

  missing = [
      s["shot_id"]
      for s in shots
      if not (out_dir / f"shot_{s['shot_id']:03d}.mp4").exists()
  ]
  bgms = sorted(out_dir.glob("bgm.*"))
  if missing or not bgms:
    print(f">>> 缺少素材（镜头 {len(missing)} 段 / 配乐 {len(bgms)} 个），跳过自动合成")
    return

  print("\n================ [阶段 5/5] 音画对齐 + 混音 + 硬字幕烧录成片 ================")
  tmp = out_dir / "_compose"
  tmp.mkdir(exist_ok=True)
  listfile = tmp / "list.txt"

  frames_all = [
      max(1, int(round((float(durations[i]) if i < len(durations) else float(s.get("duration", 5))) * FPS)))
      for i, s in enumerate(shots)
  ]
  total_target = sum(frames_all) / FPS

  lines = []
  for i, s in enumerate(shots):
    src = out_dir / f"shot_{s['shot_id']:03d}.mp4"
    frames = frames_all[i]
    native = _dur(src) or (frames / FPS)
    factor = (frames / FPS) / native
    dst = tmp / f"c{i:03d}.mp4"
    subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
            "-an", "-vf",
            f"setpts=PTS*{factor:.8f},fps={FPS},scale=480:864,setsar=1,format=yuv420p",
            "-frames:v", str(frames),
            "-c:v", "libx264", "-crf", "19", "-preset", "veryfast",
            "-r", str(FPS), str(dst),
        ],
        check=True,
    )
    lines.append(f"file '{dst.as_posix()}'")

  listfile.write_text("\n".join(lines), encoding="utf-8")

  full_voice = _build_full_voice_track(shots, frames_all, out_dir, tmp)

  srt_path = out_dir / "字幕.srt"
  burn_sub = bool(project.get("burn_subtitles", True)) and srt_path.exists() and srt_path.stat().st_size > 10
  vf_args = []
  if burn_sub:
    esc_srt = srt_path.as_posix().replace(":", "\\:")
    style = (
        "FontName=Microsoft YaHei,FontSize=15,PrimaryColour=&H00FFFFFF,"
        "OutlineColour=&H00000000,BorderStyle=1,Outline=1.5,Shadow=0.5,"
        "Alignment=2,MarginV=58,MarginL=16,MarginR=16"
    )
    vf_args = ["-vf", f"subtitles='{esc_srt}':force_style='{style}'"]

  dst = out_dir / "成片.mp4"
  if dst.exists():
    stamp = time.strftime("%H%M%S")
    dst.rename(out_dir / f"成片_旧版_{stamp}.mp4")
    print(f"  -> 旧成片已归档为 成片_旧版_{stamp}.mp4")

  if full_voice and full_voice.exists():
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(listfile),
        "-stream_loop", "-1", "-i", str(bgms[0]),
        "-i", str(full_voice),
        "-filter_complex",
        "[1:a]volume=-20dB[bgm];[2:a]volume=+2dB[vox];[bgm][vox]amix=inputs=2:duration=shortest:normalize=0[aout]",
        "-map", "0:v:0", "-map", "[aout]",
    ]
    if vf_args:
      cmd += vf_args + ["-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
    else:
      cmd += ["-c:v", "copy"]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{total_target:.3f}", str(dst)]
    subprocess.run(cmd, check=True)
    mode_desc = "多角色配音 + BGM混流" + (" + 硬字幕烧录" if burn_sub else "")
  else:
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(listfile),
        "-stream_loop", "-1", "-i", str(bgms[0]),
        "-map", "0:v:0", "-map", "1:a:0",
        "-af", "volume=-16dB",
    ]
    if vf_args:
      cmd += vf_args + ["-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
    else:
      cmd += ["-c:v", "copy"]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(dst)]
    subprocess.run(cmd, check=True)
    mode_desc = "BGM配乐" + (" + 硬字幕烧录" if burn_sub else "")

  shutil.rmtree(tmp, ignore_errors=True)
  print(f"  -> 漫剧成片已合成: {dst.name}（{_dur(dst):.2f}s | {mode_desc}）")

def main():
  try:
    work_dir = resolve_target_dir()
    project_file = work_dir / "project.json"
    project = load_json_tolerant(project_file)

    keyframes_dir = work_dir / "keyframes"
    out_dir = work_dir / "output"
    keyframes_dir.mkdir(exist_ok=True)
    out_dir.mkdir(exist_ok=True)

    print(
        f">>> 启动【竖屏漫剧全自动生产线】 | 当前工程目录: {work_dir.relative_to(BASE_DIR)}"
    )
    shots = sorted(project.get("shots", []), key=lambda s: s.get("shot_id", 0))
    step1_generate_bgm(project.get("music", {}), out_dir)
    durations = step1b_generate_voices(project, shots, out_dir)
    step2_generate_keyframes(
        project,
        shots,
        project.get("character_anchor", ""),
        keyframes_dir,
    )
    step3_generate_videos(shots, durations, keyframes_dir, out_dir)
    if project.get("compose", True):
      step4_compose(project, shots, durations, out_dir)

    print("\n=====================================================================")
    print(f"漫剧全自动生产完成！可直接发布的成片位于: {out_dir / '成片.mp4'}")
    print("=====================================================================")
  except Exception as e:
    print(f"\n[运行中断] {e}")
  finally:
    if sys.stdin and sys.stdin.isatty():
      input("\n按回车键退出...")

if __name__ == "__main__":
  main()
