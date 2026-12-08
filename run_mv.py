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
# ==============================================================================

ACESTEP_WF_PATH = BASE_DIR / "workflows" / "acestep_api.json"
T2I_WF_PATH = BASE_DIR / "workflows" / "t2i_mv_api.json"
H3_WF_PATH = BASE_DIR / "workflows" / "h3_api_mv.json"
MV_ROOT = BASE_DIR / "projects" / "mv"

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

  MV_ROOT.mkdir(parents=True, exist_ok=True)
  candidates = list(MV_ROOT.rglob("project.json"))
  if not candidates:
    raise FileNotFoundError(
        "未在 projects/mv/ 下找到任何 project.json！\n"
        "请先建立目录（如 projects\\mv\\歌曲名\\project.json）后再运行。"
    )
  latest_json = max(candidates, key=lambda f: f.stat().st_mtime)
  return latest_json.parent

def format_lrc_time(seconds: float) -> str:
  mins = int(seconds // 60)
  secs = seconds % 60
  return f"[{mins:02d}:{secs:05.2f}]"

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

def _sanitize_music_tags(tags: str, has_lyrics: bool) -> str:
  """参数自动净化器：有演唱歌词时，自动剔除会抑制人声的互斥纯器乐标签。"""
  clean = tags.strip()
  if has_lyrics and clean:
    purged = re.sub(
        r",?\s*\b(no vocals|instrumental only|instrumental|solo piano intro)\b",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip(", ")
    if purged != clean:
      print("  [参数净化] 已自动从 music.tags 中剔除与人声演唱冲突的 no vocals / instrumental 标签")
      clean = purged
  return clean

def _estimate_song_duration(lyrics: str, req_duration: float) -> float:
  """根据中文歌词字数校准合理时长，避免词少时长过长导致 ACE-Step 强行乱补前奏和尾奏。"""
  clean_lines = [
      l.strip() for l in lyrics.splitlines()
      if l.strip() and not l.strip().startswith("[") and not l.strip().startswith("(")
  ]
  zh_chars = len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", "".join(clean_lines)))
  if zh_chars < 30:
    return float(req_duration)
  ideal = round(zh_chars / 2.7 + 15.0, 1)
  if req_duration > ideal + 22.0:
    print(
        f"  [智能防乱补] 检测到歌词仅 {zh_chars} 字（合理演唱约 {ideal:.0f}s），"
        f"已将生歌时长从 {req_duration}s 自动收敛为 {ideal:.0f}s，防止模型前奏拖长或末尾乱哼。"
    )
    return ideal
  return float(req_duration)

def step1_generate_song(music_cfg: dict, out_dir: Path):
  lyrics = music_cfg.get("lyrics", "")
  tags = _sanitize_music_tags(music_cfg.get("tags", ""), bool(lyrics.strip()))
  raw_duration = float(music_cfg.get("duration", 150))
  duration = _estimate_song_duration(lyrics, raw_duration)

  if lyrics:
    full_lyrics_path = out_dir / "完整歌词.txt"
    full_lyrics_path.write_text(
        f"【曲风标签】\n{tags}\n\n【完整歌词】\n{lyrics}\n", encoding="utf-8"
    )
    print(f"  -> 完整原歌词已保存至: {full_lyrics_path}")

  existing = [
      p for p in sorted(out_dir.glob("song.*"))
      if not p.stem.endswith("_clean")
  ]
  if existing:
    print(">>> 检测到已存在歌曲文件 song.*，跳过重复生成（如需重唱请先删除）。")
    return
  if not ACESTEP_WF_PATH.exists():
    print(">>> 未检测到 workflows/acestep_api.json，跳过自动生歌。")
    return
  print("\n================ [阶段 1/3] 一次性原生编曲生成完整歌曲 ================")
  wf = load_json_tolerant(ACESTEP_WF_PATH)
  seed = random.randint(1, 2**32 - 1)

  norm_lyrics = lyrics.strip()
  if norm_lyrics:
    if "[intro]" not in norm_lyrics.lower():
      norm_lyrics = "[intro]\n(instrumental intro)\n\n" + norm_lyrics
    if "[outro]" not in norm_lyrics.lower():
      norm_lyrics += "\n\n[outro]\n[end]"

  for node in wf.values():
    ctype = node.get("class_type", "")
    inputs = node.get("inputs", {})
    if "ACEStep" in ctype or "Audio" in ctype or "TextEncode" in ctype:
      if "tags" in inputs:
        tail = music_cfg.get("tags_extra", "clean ending, tight arrangement")
        inputs["tags"] = f"{tags}, {tail}" if tail else tags
      if "prompt" in inputs:
        tail = music_cfg.get("tags_extra", "clean ending")
        inputs["prompt"] = f"{tags}, {tail}" if tail else tags
      if "lyrics" in inputs:
        inputs["lyrics"] = norm_lyrics
      if "duration" in inputs:
        inputs["duration"] = duration
      if "seconds" in inputs:
        inputs["seconds"] = duration
      if "bpm" in inputs and music_cfg.get("bpm"):
        inputs["bpm"] = int(music_cfg["bpm"])
      if "keyscale" in inputs and music_cfg.get("keyscale"):
        inputs["keyscale"] = music_cfg["keyscale"]
      if "generate_audio_codes" in inputs:
        inputs["generate_audio_codes"] = True
    if "seed" in inputs:
      inputs["seed"] = seed

  pid = queue_prompt(wf)
  hist = wait_for_completion(pid)
  copied = False
  for out in hist.get("outputs", {}).values():
    for a in out.get("audio") or out.get("audios") or []:
      src = COMFY_OUTPUT_DIR / a.get("subfolder", "") / a["filename"]
      ext = src.suffix or ".flac"
      dst = out_dir / f"song{ext}"
      if src.exists():
        shutil.copy2(src, dst)
        print(f"  -> 完整原唱歌曲已保存至: {dst}")
        copied = True
  if not copied:
    print(
        "  [警告] 未捕获到音频输出！请检查 COMFY_OUTPUT_DIR 路径是否正确，以及工作流末尾是否使用了 SaveAudio 节点。"
    )
  free_vram()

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

def _tail_silence(p: Path, noise_db: float = -35.0) -> float:
  ff = _ffmpeg_bin()
  if not ff or not Path(p).exists():
    return 0.0
  r = subprocess.run(
      [ff, "-hide_banner", "-i", str(p),
       "-af", f"silencedetect=n={noise_db}dB:d=1.0", "-f", "null", "-"],
      capture_output=True, text=True, errors="ignore",
  )
  log = (r.stderr or "") + (r.stdout or "")
  starts = re.findall(r"silence_start: ([\d.]+)", log)
  ends = re.findall(r"silence_end: ([\d.]+)", log)
  total = _dur(p)
  if starts and len(starts) > len(ends):
    return max(0.0, total - float(starts[-1]))
  return 0.0

def step1c_qc_song(music_cfg: dict, out_dir: Path, max_retry: int = 2):
  songs = [p for p in sorted(out_dir.glob("song.*")) if not p.stem.endswith("_clean")]
  if not songs:
    return
  song = songs[0]
  for attempt in range(max_retry + 1):
    tail = _tail_silence(song)
    if tail <= 3.0:
      print(f"  -> 歌曲收尾检查通过（尾部静音 {tail:.2f}s）")
      return
    if attempt == max_retry:
      print(f"  [警告] 歌曲尾部静音仍有 {tail:.2f}s，保留当前版本")
      return
    print(f"  [提示] 歌曲尾部静音 {tail:.2f}s，重新生成（第 {attempt + 1} 次重试）")
    song.unlink(missing_ok=True)
    for old in out_dir.glob("song_clean*"):
      old.unlink(missing_ok=True)
    step1_generate_song(music_cfg, out_dir)
    songs = [p for p in sorted(out_dir.glob("song.*")) if not p.stem.endswith("_clean")]
    if not songs:
      return
    song = songs[0]

def _trim_head_and_tail_by_asr(
    audio: Path, segs: list, out_dir: Path, max_intro: float = 14.0, tail_pad: float = 4.5,
    intro_keep: float = 7.5,
) -> tuple:
  """防误切增强版：跳过单字吟唱误判，保留完整黄金前奏；确保末句唱完后保留尾音并强制末尾平滑淡出。"""
  total = _dur(audio)
  if total <= 0:
    return audio, 0.0

  # 过滤掉纯语气词/单字吟唱（如 "啊"、"哦"），只认真正大于等于 2 个字的唱词句
  real_segs = [
      s for s in segs
      if len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", s.get("subtitle_text", ""))) >= 2
  ]
  if not real_segs:
    real_segs = segs

  first_start = min(float(s.get("start_time", 0) or 0) for s in real_segs) if real_segs else 0.0
  last_end = max(float(s.get("end_time", 0) or 0) for s in real_segs) if real_segs else total

  # 1. 前奏保护：只有真唱词晚于 max_intro（默认14秒）才裁头，且保留 intro_keep（7.5秒）完整编曲
  trim_start = 0.0
  if first_start > max_intro:
    trim_start = max(0.0, first_start - intro_keep)

  # 2. 结尾保护：只有末句之后拖尾超过 7.5 秒才裁尾，并保留 tail_pad（4.5秒）自然尾音
  trim_end = total
  if last_end > 15.0 and (total - last_end) > 7.5:
    trim_end = min(total, last_end + tail_pad)

  clean_dur = max(5.0, trim_end - trim_start)
  cleaned = out_dir / f"{audio.stem}_clean.flac"
  ff = _ffmpeg_bin()

  # 无论是否裁剪，都在最末尾强制加上 2.5 秒平滑淡出，彻底根治“结尾突然没了”
  af_filters = []
  if trim_start > 0.5:
    af_filters.append("afade=t=in:st=0:d=1.5")
  fade_out_st = max(0.0, clean_dur - 2.5)
  af_filters.append(f"afade=t=out:st={fade_out_st:.3f}:d=2.5")

  cmd = [
      ff, "-y", "-hide_banner", "-loglevel", "error",
      "-ss", f"{trim_start:.3f}",
      "-i", str(audio),
      "-t", f"{clean_dur:.3f}",
      "-af", ",".join(af_filters),
      "-c:a", "flac", str(cleaned),
  ]
  subprocess.run(cmd, check=True)
  print(
      f"  -> [智能音轨精修] 首句真唱 {first_start:.2f}s / 末句结束 {last_end:.2f}s | "
      f"裁头 {trim_start:.2f}s，裁尾 {total - trim_end:.2f}s，末尾已加 2.5s 平滑淡出（总长 {clean_dur:.2f}s）"
  )
  return cleaned, trim_start

def _asr_lines(audio: Path, out_dir: Path) -> list:
  cache = out_dir / "_asr_segs.json"
  try:
    if cache.exists():
      c = json.loads(cache.read_text(encoding="utf-8"))
      if abs(float(c.get("mtime", 0)) - Path(audio).stat().st_mtime) < 1.0:
        print(f"  -> 复用已缓存唱词（{len(c.get('segments') or [])} 段）")
        return c.get("segments") or []
  except Exception:
    pass
  exe = shutil.which("mediakit-cli")
  if not exe:
    print("  [提示] 未找到 mediakit-cli，跳过 ASR 对轴（字幕将退回按时长估算）")
    return []
  ff = _ffmpeg_bin()
  wav = out_dir / "_asr.wav"
  subprocess.run(
      [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(audio),
       "-ac", "1", "-ar", "16000", str(wav)],
      check=True,
  )
  print("\n================ [阶段 1.5] 识别真实唱词时间 ================")
  sub = subprocess.run(
      [exe, "video", "asr-subtitles", "--audio-url", str(wav),
       "--content-type", "singing", "--language", "cmn-Hans-CN"],
      capture_output=True, text=True, errors="ignore",
  )
  try:
    tid = json.loads(sub.stdout)["task_id"]
  except Exception:
    print(f"  [提示] ASR 提交失败：{(sub.stdout or sub.stderr)[:200]}")
    return []
  q = subprocess.run(
      [exe, "shared", "query-task", "--task-id", tid, "--poll-complete"],
      capture_output=True, text=True, errors="ignore",
  )
  try:
    data = json.loads(q.stdout)
    segs = data.get("subtitles") or []
    print(f"  -> 识别到 {len(segs)} 段唱词，音频 {data.get('duration')}s")
    try:
      cache.write_text(
          json.dumps(
              {"mtime": Path(audio).stat().st_mtime, "segments": segs},
              ensure_ascii=False,
          ),
          encoding="utf-8",
      )
    except Exception:
      pass
    return segs
  except Exception:
    print("  [提示] ASR 结果解析失败，跳过对轴")
    return []

def _align_lyrics(lyrics: list, segs: list, total: float = 0.0) -> list:
  import difflib

  def norm(s):
    return re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", s)

  lines = [norm(x) for x in lyrics]
  texts = [norm(s.get("subtitle_text", "")) for s in segs]
  n, m = len(lines), len(segs)
  if not n or not m or not any(texts):
    return []

  def score(i, k, j):
    cand = "".join(lines[i:i + k])
    seg_t = texts[j]
    if not cand or not seg_t:
      return -9.0
    ratio = difflib.SequenceMatcher(None, cand, seg_t).ratio()
    cover = min(len(cand), len(seg_t)) / max(1, max(len(cand), len(seg_t)))
    s = ratio * 0.65 + cover * 0.35
    return s if s >= 0.40 else -9.0

  NEG = -1e9
  dp = [[NEG] * (m + 1) for _ in range(n + 1)]
  bk = [[None] * (m + 1) for _ in range(n + 1)]
  dp[0][0] = 0.0
  for i in range(n + 1):
    for j in range(m + 1):
      cur = dp[i][j]
      if cur <= NEG / 2:
        continue
      if j < m and cur > dp[i][j + 1]:
        dp[i][j + 1] = cur
        bk[i][j + 1] = (i, j, "skip_seg")
      if i < n and cur - 0.12 > dp[i + 1][j]:
        dp[i + 1][j] = cur - 0.12
        bk[i + 1][j] = (i, j, "skip_line")
      if i < n and j < m:
        for k in (1, 2, 3):
          if i + k > n:
            break
          s = score(i, k, j)
          if s > -8 and cur + s > dp[i + k][j + 1]:
            dp[i + k][j + 1] = cur + s
            bk[i + k][j + 1] = (i, j, ("match", k))

  end_i = max(range(n + 1), key=lambda x: dp[x][m])
  if dp[end_i][m] <= NEG / 2:
    end_i = 0
  matches, i, j = [], end_i, m
  while i > 0 or j > 0:
    step = bk[i][j]
    if step is None:
      break
    pi, pj, act = step
    if isinstance(act, tuple):
      matches.append((pi, act[1], pj))
    i, j = pi, pj
  matches.reverse()

  starts = [None] * n
  for li, k, si in matches:
    st = float(segs[si].get("start_time", 0) or 0)
    en = float(segs[si].get("end_time", st + 1) or st + 1)
    if en <= st:
      en = st + 1.0
    chars = [max(1, len(lines[j])) for j in range(li, li + k)]
    acc = sum(chars)
    t = st
    for j, c in zip(range(li, li + k), chars):
      starts[j] = t
      t += (en - st) * c / acc

  known = [j for j in range(n) if starts[j] is not None]
  if not known:
    return []
  limit = (total - 0.3) if total > 0 else max(
      float(segs[-1].get("end_time", 0) or 0), 1.0) + 1.0
  for j in range(n):
    if starts[j] is not None:
      continue
    prev = max([k for k in known if k < j], default=None)
    nxt = min([k for k in known if k > j], default=None)
    if prev is None and nxt is None:
      starts[j] = 0.0
    elif prev is None:
      starts[j] = max(0.0, starts[nxt] - 3.0 * (nxt - j))
    elif nxt is None:
      span = max(0.6, limit - starts[prev])
      left = (n - 1 - prev) or 1
      starts[j] = starts[prev] + span * (j - prev) / left
    else:
      span = starts[nxt] - starts[prev]
      starts[j] = starts[prev] + span * (j - prev) / (nxt - prev)

  for j in range(1, n):
    if starts[j] < starts[j - 1] + 0.45:
      starts[j] = starts[j - 1] + 0.45
  if limit > 0 and starts[-1] > limit:
    scale = limit / starts[-1]
    starts = [s * scale for s in starts]
  return starts

def _smooth_starts(starts: list, total: float, gmin: float = 2.2) -> list:
  if not starts:
    return starts
  u = [s - i * gmin for i, s in enumerate(starts)]
  vals, wts = [], []
  for v in u:
    vals.append(v)
    wts.append(1.0)
    while len(vals) > 1 and vals[-2] > vals[-1]:
      w = wts[-2] + wts[-1]
      v2 = (vals[-2] * wts[-2] + vals[-1] * wts[-1]) / w
      vals[-2:] = [v2]
      wts[-2:] = [w]
  out = []
  for v, w in zip(vals, wts):
    out.extend([v] * int(round(w)))
  while len(out) < len(starts):
    out.append(out[-1] if out else 0.0)
  t = [max(0.05, o + i * gmin) for i, o in enumerate(out[: len(starts)])]
  limit = total - 1.2
  if t[-1] > limit > 0:
    t = [x * limit / t[-1] for x in t]
  return t

def _plan_timeline(shots: list, music_cfg: dict, audio: Path, out_dir: Path):
  lyrics = [
      l.strip()
      for l in (music_cfg.get("lyrics") or "").splitlines()
      if l.strip() and not l.strip().startswith("[") and not l.strip().startswith("(")
  ]
  segs = _asr_lines(audio, out_dir) if lyrics else []
  trim_offset = 0.0
  if segs:
    trimmed_audio, trim_offset = _trim_head_and_tail_by_asr(
        audio,
        segs,
        out_dir,
        max_intro=float(music_cfg.get("max_intro", 14.0)),
        tail_pad=float(music_cfg.get("tail_pad", 4.5)),
        intro_keep=float(music_cfg.get("intro_keep", 7.5)),
    )
    if trimmed_audio != audio:
      audio = trimmed_audio
      shifted_segs = []
      for s in segs:
        ns = dict(s)
        ns["start_time"] = max(0.0, float(s.get("start_time", 0) or 0) - trim_offset)
        ns["end_time"] = max(0.0, float(s.get("end_time", 0) or 0) - trim_offset)
        shifted_segs.append(ns)
      segs = shifted_segs

  total = _dur(audio) or float(music_cfg.get("duration") or 150)
  starts = _align_lyrics(lyrics, segs, total) if segs else []

  if not starts:
    durations = [float(s.get("duration", 4)) for s in shots]
    scale = total / max(0.1, sum(durations))
    durations = [d * scale for d in durations]
    print("  -> 未取到真实唱词，按 project.json 时长等比缩放到音频总长")
    return audio, durations, None

  line_starts = _smooth_starts([max(0.05, s) for s in starts], total, 2.2)
  n_intro = 0
  for s in shots[:-1]:
    if str(s.get("narration") or "").strip():
      break
    n_intro += 1
  n_intro = max(1, min(n_intro, len(shots) - 1))

  weights = [max(0.5, float(shots[i].get("duration") or 1.0)) for i in range(n_intro)]
  wsum = sum(weights)
  durations = [line_starts[0] * w / wsum for w in weights]
  for i in range(1, len(line_starts)):
    durations.append(max(0.3, line_starts[i] - line_starts[i - 1]))
  tail_n = 0
  for s in reversed(shots):
    if str(s.get("narration") or "").strip():
      break
    tail_n += 1
  tail_n = min(len(shots), tail_n + 1)
  tail_len = max(0.8, total - sum(durations))
  tw = [max(0.5, float(shots[len(shots) - tail_n + k].get("duration") or 1.0)) for k in range(tail_n)]
  tws = sum(tw)
  durations.extend(tail_len * w / tws for w in tw)
  drift = total - sum(durations)
  durations[-1] = round(durations[-1] + drift, 3)
  if len(durations) != len(shots):
    print(f"  [提示] 生成 {len(durations)} 个时长 / 镜头 {len(shots)} 个，按镜头数对齐")
    durations = (durations + [total / max(1, len(shots))] * len(shots))[: len(shots)]
  print(
      f"  -> 按真实唱词卡点：原生前奏 {line_starts[0]:.2f}s，开场空镜 {n_intro} 个，"
      f"共 {len(shots)} 镜，总长 {sum(durations):.2f}s / 音频 {total:.2f}s"
  )
  return audio, durations, line_starts

def step1b_prepare(project: dict, out_dir: Path):
  music_cfg = project.get("music", {})
  shots = sorted(project.get("shots", []), key=lambda s: s.get("shot_id", 0))
  songs = [p for p in sorted(out_dir.glob("song.*")) if not p.stem.endswith("_clean")]
  if not songs:
    print(">>> 未找到歌曲文件，跳过对轴")
    return None, [float(s.get("duration", 4)) for s in shots], None
  audio, durations, line_starts = _plan_timeline(shots, music_cfg, songs[0], out_dir)
  return audio, durations, line_starts

def step2_generate_keyframes(
    project: dict, shots: list, character_anchor: str, keyframes_dir: Path
):
  if not T2I_WF_PATH.exists():
    print(">>> 未检测到 workflows/t2i_mv_api.json，跳过首帧生成。")
    return
  print(
      "\n================ [阶段 2/3] 批量绘制"
      f" {len(shots)} 张横屏 MV 首帧 ================"
  )
  base_wf = load_json_tolerant(T2I_WF_PATH)
  style_seed = random.randint(1, 2**32 - 1)
  proj_style = project.get(
      "style_suffix",
      "anime film style, 2D hand-drawn illustration, cel shaded, cinematic volumetric light, no text",
  )
  proj_neg = project.get(
      "negative_prompt",
      "text, watermark, letters, numbers, printed characters, photorealistic, 3d render, low quality, extra limbs",
  )

  for shot in shots:
    sid = shot["shot_id"]
    dst = keyframes_dir / f"{sid:03d}.png"
    if dst.exists():
      print(f"  -> 第 {sid:03d} 镜首帧已存在，自动跳过。")
      continue

    raw_prompt = shot.get("keyframe_t2i_prompt", "")
    low_p = raw_prompt.lower()
    empty_scene = any(k in low_p for k in ("nobody", "no people", "empty room", "empty shot"))
    other_char = any(
        k in low_p
        for k in (
            "another girl",
            "another boy",
            "girl below",
            "girl standing in the rubble",
            "stranger",
            "passerby",
            "silhouette of a long-haired",
        )
    )
    use_anchor = bool(
        character_anchor
        and not empty_scene
        and not other_char
        and not shot.get("no_anchor")
        and character_anchor.lower() not in low_p
    )
    body = f"{raw_prompt}, {proj_style}" if proj_style else raw_prompt
    if "piano key" in low_p or "keyboard" in low_p:
      body += ", black and white ivory piano keys only, no letters, no printed characters"
    if "hand" in low_p or "finger" in low_p or "fingertip" in low_p:
      body += ", anatomically correct hand with five fingers, natural relaxed fingers"
    t2i_prompt = (
        f"{body}, character reference: {character_anchor}"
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
      if "negative_prompt" in inputs:
        inputs["negative_prompt"] = proj_neg
      if "seed" in inputs:
        inputs["seed"] = style_seed + sid

    print(f"  正在绘制第 {sid:03d} 镜横屏 MV 首帧...")
    pid = queue_prompt(wf)
    hist = wait_for_completion(pid)
    for out in hist.get("outputs", {}).values():
      for img in out.get("images") or []:
        src = COMFY_OUTPUT_DIR / img.get("subfolder", "") / img["filename"]
        if src.exists():
          shutil.copy2(src, dst)
          print(f"    已保存首帧: {dst}")
  free_vram()

def step3_generate_mv_videos(
    shots: list, keyframes_dir: Path, out_dir: Path, durations: list = None
):
  print(
      "\n================ [阶段 3] 按节拍动态渲染"
      f" {len(shots)} 段 MV 视频 ================"
  )
  base_wf = load_json_tolerant(H3_WF_PATH)

  for idx, shot in enumerate(shots):
    sid = shot["shot_id"]
    dur = (
        float(durations[idx])
        if durations and idx < len(durations)
        else float(shot.get("duration", 4))
    )
    dst = out_dir / f"shot_{sid:03d}.mp4"
    if dst.exists():
      print(f"  -> 第 {sid:03d} 镜 MV 视频已存在，自动跳过（支持单镜删除重做）。")
      continue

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

    tag = f"{dur:.2f}s | 副歌高潮二采" if refine_enabled else f"{dur:.2f}s | 2步极速直出"
    print(f"  正在渲染第 {sid:03d} 镜 MV 视频 [{tag}]...")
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

  print("  -> 视频段渲染完成")

def _srt_time(seconds: float) -> str:
  ms = int(round(seconds * 1000))
  h, ms = divmod(ms, 3600000)
  m, ms = divmod(ms, 60000)
  s, ms = divmod(ms, 1000)
  return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def _write_subtitles(project: dict, shots: list, durations: list, out_dir: Path):
  song_title = project.get("title") or out_dir.parent.name
  lrc_lines = [f"[ti:{song_title}]", ""]
  srt_lines = []
  rows = ["镜号\t起\t止\t时长\t歌词"]
  t, idx = 0.0, 1
  for i, shot in enumerate(shots):
    dur = float(durations[i])
    text = (shot.get("narration") or "").strip()
    st, en = t, t + dur
    if text:
      srt_lines += [str(idx), f"{_srt_time(st)} --> {_srt_time(en)}", text, ""]
      lrc_lines.append(f"{format_lrc_time(st)}{text}")
      idx += 1
    rows.append(
        f"{shot['shot_id']:03d}\t{st:.2f}\t{en:.2f}\t{dur:.2f}\t{text or '（前奏/间奏·空镜）'}"
    )
    t += dur

  (out_dir / "字幕.srt").write_text("\n".join(srt_lines), encoding="utf-8")
  (out_dir / "MV同步歌词.lrc").write_text("\n".join(lrc_lines) + "\n", encoding="utf-8")
  (out_dir / "分镜切点表.txt").write_text("\n".join(rows), encoding="utf-8")
  print("  -> 字幕.srt / MV同步歌词.lrc / 分镜切点表.txt 已生成")

def step4_compose(project: dict, out_dir: Path, durations: list, audio: Path):
  ff = _ffmpeg_bin()
  if not ff:
    print(">>> 未找到 ffmpeg，跳过自动合成（可用剪映手动拼接）")
    return

  shots = sorted(project.get("shots", []), key=lambda s: s.get("shot_id", 0))
  missing = [
      s["shot_id"] for s in shots
      if not (out_dir / f"shot_{s['shot_id']:03d}.mp4").exists()
  ]
  if missing:
    print(f">>> 缺少 {len(missing)} 段镜头素材，跳过自动合成（补齐后重跑即可）")
    return
  if not audio or not Path(audio).exists():
    print(">>> 缺少音频文件，跳过自动合成")
    return

  total = _dur(audio)
  print("\n================ [阶段 4] 逐段重编码 + 合成成片 ================")
  tmp = out_dir / "_compose"
  tmp.mkdir(exist_ok=True)
  listfile = tmp / "list.txt"

  frames_all = [
      max(1, int(round((float(durations[i]) if i < len(durations) else float(s.get("duration", 4))) * FPS)))
      for i, s in enumerate(shots)
  ]
  want = max(1, int(round(total * FPS)))
  gap = want - sum(frames_all)
  if gap:
    frames_all[-1] = max(1, frames_all[-1] + gap)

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
            f"setpts=PTS*{factor:.8f},fps={FPS},scale=864:480,setsar=1,format=yuv420p",
            "-frames:v", str(frames),
            "-c:v", "libx264", "-crf", "19", "-preset", "veryfast",
            "-r", str(FPS), str(dst),
        ],
        check=True,
    )
    lines.append(f"file '{dst.as_posix()}'")

  listfile.write_text("\n".join(lines), encoding="utf-8")
  dst = out_dir / "成片.mp4"
  if dst.exists():
    stamp = time.strftime("%H%M%S")
    dst.rename(out_dir / f"成片_旧版_{stamp}.mp4")
    print(f"  -> 旧成片已归档为 成片_旧版_{stamp}.mp4")
  subprocess.run(
      [
          ff, "-y", "-hide_banner", "-loglevel", "error",
          "-f", "concat", "-safe", "0", "-i", str(listfile), "-i", str(audio),
          "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
          "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
          "-shortest", str(dst),
      ],
      check=True,
  )
  shutil.rmtree(tmp, ignore_errors=True)
  (out_dir / "_asr.wav").unlink(missing_ok=True)
  print(f"  -> 成片已合成: {dst.name}（{_dur(dst):.2f}s / {sum(frames_all)} 帧）")

  _write_subtitles(project, shots, durations, out_dir)
  _write_asset_index(project, shots, out_dir, dst, audio)

def _write_asset_index(project: dict, shots: list, out_dir: Path, movie: Path, audio: Path):
  n = len(shots)
  title = project.get("title") or out_dir.parent.name
  rows = [
      f"# 素材清单 · {title}",
      "",
      f"> 生成时间：{time.strftime('%Y-%m-%d %H:%M')}　镜头 {n} 段　成片 {_dur(movie):.2f}s",
      "",
      "## 手工剪辑四件套",
      "",
      "| 文件 | 用途 |",
      "|---|---|",
      f"| `output\\shot_001.mp4` ～ `shot_{n:03d}.mp4` | 主视频轨，按切点表顺序铺 |",
      f"| `output\\{audio.name}` | 音频轨，起点对 0 秒 |",
      "| `output\\字幕.srt` | 文本 → 本地字幕导入 |",
      "| `output\\分镜切点表.txt` | 每段素材的起止与对应歌词 |",
  ]
  (out_dir / "素材清单.md").write_text("\n".join(rows) + "\n", encoding="utf-8")
  print("  -> 素材清单.md 已生成")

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
        f">>> 启动【横屏音乐 MV 生产线】 | 当前工程目录: {work_dir.relative_to(BASE_DIR)}"
    )
    step1_generate_song(project.get("music", {}), out_dir)
    step1c_qc_song(project.get("music", {}), out_dir)
    audio, durations, line_starts = step1b_prepare(project, out_dir)
    if audio and durations:
      total = _dur(audio)
      print(
          f"  [时间轴校验] 音频 {total:.2f}s / 分镜合计 {sum(durations):.2f}s / "
          f"镜数 {len(durations)}"
      )
    step2_generate_keyframes(
        project,
        project.get("shots", []),
        project.get("character_anchor", ""),
        keyframes_dir,
    )
    step3_generate_mv_videos(
        project.get("shots", []), keyframes_dir, out_dir, durations
    )
    shots = sorted(project.get("shots", []), key=lambda s: s.get("shot_id", 0))
    if project.get("compose", True):
      step4_compose(project, out_dir, durations, audio)
    else:
      _write_subtitles(project, shots, durations, out_dir)
      print("\n>>> 按设定跳过合并（project.json 的 compose=false）：已输出分段、字幕、歌词与切点表")

    print("\n=====================================================================")
    print(f"音乐 MV 全自动生产完成！成片素材位于: {out_dir}")
    print("=====================================================================")
  except Exception as e:
    print(f"\n[运行中断] {e}")
  finally:
    if sys.stdin and sys.stdin.isatty():
      input("\n按回车键退出...")

if __name__ == "__main__":
  main()