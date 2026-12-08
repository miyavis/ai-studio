import asyncio
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from core.comfy_client import (
    BASE_DIR,
    COMFY_OUTPUT_DIR,
    FPS,
    free_vram,
    load_json_tolerant,
    queue_prompt,
    resolve_target_dir,
    wait_for_completion,
)
from core.media_utils import (
    archive_existing_movie,
    concat_video_segments,
    ffmpeg_bin,
    media_dur,
    srt_time,
)
from core.workflow_runner import render_h3_videos, render_keyframes, run_acestep

ACESTEP_WF_PATH = BASE_DIR / "workflows" / "acestep_api.json"
TTS_QWEN3_WF_PATH = BASE_DIR / "workflows" / "tts_qwen3_api.json"
T2I_WF_PATH = BASE_DIR / "workflows" / "t2i_comic_api.json"
H3_WF_PATH = BASE_DIR / "workflows" / "h3_api.json"
COMIC_ROOT = BASE_DIR / "projects" / "comic"

QWEN3_VOICE_DESIGN = {
    "旁白": ("成熟稳重的男声旁白，吐字清晰，富有故事感与悬念张力，语速适中偏快", 1008601),
    "男主": ("年轻冷峻的青年男声，低沉富有磁性，语气果断冷静，带有强者的压迫感", 1008602),
    "女主": ("清亮甜美的年轻女声，音色干净通透，情感细腻自然，富有表现力", 1008603),
    "反派": ("阴鸷低沉的成年男声，语气傲慢嚣张且带有狠辣感，极具戏剧冲突", 1008604),
    "萝莉": ("清脆灵动的小女孩童声，天真烂漫，音色清澈如天籁", 1008605),
    "老者": ("苍老深沉的老者男声，声音沙哑厚重，充满岁月沧桑与威严感", 1008606),
}

EDGE_VOICE_MAP = {
    "旁白": ("zh-CN-YunxiNeural", "+12%", "+0Hz"),
    "男主": ("zh-CN-YunjianNeural", "+12%", "-2Hz"),
    "女主": ("zh-CN-XiaoxiaoNeural", "+12%", "+0Hz"),
    "反派": ("zh-CN-YunyangNeural", "+8%", "-4Hz"),
    "萝莉": ("zh-CN-XiaoyiNeural", "+15%", "+4Hz"),
    "老者": ("zh-CN-YunzeNeural", "+5%", "-5Hz"),
}

def step1_generate_bgm(music_cfg: dict, out_dir: Path):
  if list(out_dir.glob("bgm.*")):
    print(">>> 检测到已存在配乐文件 bgm.*，跳过重复生成。")
    return
  print("\n================ [阶段 1/5] 自动生成漫剧纯器乐配乐 ================")
  raw_tags = music_cfg.get("tags", "cinematic background score, dramatic atmosphere")
  tags = f"{raw_tags}, instrumental only, no vocals, no singing"
  ok = run_acestep(
      ACESTEP_WF_PATH,
      tags,
      "[inst]",
      float(music_cfg.get("duration", 150)),
      out_dir / "bgm.flac",
      bpm=int(music_cfg.get("bpm") or 0),
      keyscale=music_cfg.get("keyscale", ""),
      use_lm=False,
  )
  if not ok:
    print("  [警告] 未捕获到配乐输出，请检查 acestep_api.json 节点配置。")

def _norm_speaker(spk: str) -> str:
  s = (spk or "旁白").strip()
  if s in QWEN3_VOICE_DESIGN:
    return s
  if any(k in s for k in ("萝莉", "小女孩", "少女", "萌妹", "妹妹")):
    return "萝莉"
  if any(k in s for k in ("女", "姐", "娘", "公主", "皇后", "太太")):
    return "女主"
  if any(k in s for k in ("反派", "魔", "恶", "BOSS", "boss")):
    return "反派"
  if any(k in s for k in ("老", "爷", "师父", "长老", "系统")):
    return "老者"
  if any(k in s for k in ("男主", "少爷", "殿下", "将军", "战神")):
    return "男主"
  return "旁白"

def _qwen3_tts_one(base_wf: dict, text: str, instruct: str, seed: int, dst: Path):
  wf = json.loads(json.dumps(base_wf))
  for node in wf.values():
    ct, inp = node.get("class_type", ""), node.get("inputs", {})
    if ct == "Qwen3VoiceDesign":
      inp["seed"], inp["language"] = int(seed), "Chinese"
      for field, val in (("text", text), ("instruct", instruct)):
        ref = inp.get(field)
        if isinstance(ref, list) and str(ref[0]) in wf:
          wf[str(ref[0])].setdefault("inputs", {})["text"] = val
        else:
          inp[field] = val
    if "SaveAudio" in ct and "filename_prefix" in inp:
      inp["filename_prefix"] = f"audio/tts_{dst.stem}"
  hist = wait_for_completion(queue_prompt(wf))
  for out in hist.get("outputs", {}).values():
    for a in out.get("audio") or out.get("audios") or []:
      src = COMFY_OUTPUT_DIR / a.get("subfolder", "") / a["filename"]
      if src.exists():
        shutil.copy2(src, dst)
        return
  raise RuntimeError("Qwen3-TTS 未捕获到音频输出")

async def _edge_tts_one(text: str, voice: str, rate: str, pitch: str, dst: Path):
  import edge_tts
  for attempt in range(3):
    try:
      await edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch).save(str(dst))
      if dst.exists() and dst.stat().st_size > 200:
        return
    except Exception:
      if attempt == 2:
        raise
      await asyncio.sleep(1.2 * (attempt + 1))

def _find_voice(tts_dir: Path, sid: int) -> Path:
  for ext in (".flac", ".wav", ".mp3"):
    p = tts_dir / f"voice_{sid:03d}{ext}"
    if p.exists() and p.stat().st_size > 200:
      return p
  return None

def step1b_generate_voices(project: dict, shots: list, out_dir: Path) -> list:
  base_durs = [float(s.get("duration", 5.0)) for s in shots]
  if not project.get("tts_enabled", True) or not any((s.get("narration") or "").strip() for s in shots):
    return base_durs

  use_qwen3 = TTS_QWEN3_WF_PATH.exists() and str(project.get("tts_engine", "qwen3")).lower() != "edge"
  qwen3_wf = load_json_tolerant(TTS_QWEN3_WF_PATH) if use_qwen3 else None
  print(f"\n================ [阶段 2/5] 多角色 AI 自动配音（{'本地 Qwen3-TTS' if use_qwen3 else '云端 Edge-TTS'}） ================")

  tts_dir = out_dir / "tts"
  tts_dir.mkdir(exist_ok=True)
  custom_design = project.get("voice_design") or {}
  base_seed = int(project.get("voice_seed") or 880000)
  aligned, used_gpu = [], False

  for shot in shots:
    sid, raw_text = shot["shot_id"], (shot.get("narration") or "").strip()
    orig_dur = float(shot.get("duration", 5.0))
    if not raw_text:
      aligned.append(orig_dur)
      continue

    speaker = (shot.get("speaker") or "").strip()
    emotion = (shot.get("emotion") or "").strip()
    m = re.match(r"^([^\s：:]{1,8})[：:]\s*(.+)$", raw_text)
    clean_text = m.group(2) if (m and not speaker) else raw_text
    if m and not speaker:
      speaker = m.group(1)

    audio_file = _find_voice(tts_dir, sid)
    if not audio_file:
      key = _norm_speaker(speaker)
      if use_qwen3 and qwen3_wf:
        inst, off = QWEN3_VOICE_DESIGN[key]
        inst = custom_design.get(speaker) or custom_design.get(key) or inst
        if emotion:
          inst += f"，当前语气情绪：{emotion}"
        try:
          dst = tts_dir / f"voice_{sid:03d}.flac"
          print(f"  正在本地合成第 {sid:03d} 镜 [{speaker or '旁白'}]: {clean_text}")
          _qwen3_tts_one(qwen3_wf, clean_text, inst, base_seed + off, dst)
          audio_file, used_gpu = dst, True
        except Exception as e:
          print(f"  [提示] Qwen3-TTS 失败（{e}），切换 Edge-TTS 兜底...")

      if not audio_file:
        try:
          import edge_tts  # noqa: F401
        except ImportError:
          subprocess.run([sys.executable, "-m", "pip", "install", "-q", "edge-tts"], check=False)
        try:
          v, r, p = EDGE_VOICE_MAP[key]
          dst = tts_dir / f"voice_{sid:03d}.mp3"
          print(f"  正在云端合成第 {sid:03d} 镜 [{speaker or '旁白'}]: {clean_text}")
          asyncio.run(_edge_tts_one(clean_text, v, r, p, dst))
          audio_file = dst
        except Exception as e:
          print(f"  [警告] 第 {sid:03d} 镜配音失败: {e}")

    if audio_file and audio_file.exists():
      need = max(orig_dur, round(media_dur(audio_file) + 0.35, 2))
      aligned.append(need)
    else:
      aligned.append(orig_dur)

  if used_gpu:
    free_vram()
  return aligned

def _write_comic_subtitles(shots: list, durations: list, out_dir: Path):
  subtitles, srt_lines, tts_dir = [], [], out_dir / "tts"
  t, idx = 0.0, 1
  for i, shot in enumerate(shots):
    dur = float(durations[i])
    text = re.sub(r"^[^\s：:]{1,8}[：:]\s*", "", (shot.get("narration") or "").strip())
    subtitles.append(text)
    if text:
      vp = _find_voice(tts_dir, shot["shot_id"])
      sub_dur = min(dur, media_dur(vp) + 0.15) if vp else dur
      srt_lines += [str(idx), f"{srt_time(t)} --> {srt_time(t + max(0.5, sub_dur))}", text, ""]
      idx += 1
    t += dur
  (out_dir / "字幕台词.txt").write_text("\n".join(subtitles), encoding="utf-8")
  (out_dir / "字幕.srt").write_text("\n".join(srt_lines), encoding="utf-8")

def step4_compose(project: dict, shots: list, durations: list, out_dir: Path):
  ff = ffmpeg_bin()
  bgms = sorted(out_dir.glob("bgm.*"))
  if not ff or not bgms or any(not (out_dir / f"shot_{s['shot_id']:03d}.mp4").exists() for s in shots):
    print(">>> 缺少部分素材或 ffmpeg，跳过自动合成。")
    return

  print("\n================ [阶段 5/5] 音画对齐 + 混音 + 硬字幕烧录成片 ================")
  frames_all = [max(1, int(round(float(durations[i]) * FPS))) for i in range(len(shots))]
  total_target = sum(frames_all) / FPS
  tmp = out_dir / "_compose"
  tmp.mkdir(exist_ok=True)
  listfile = concat_video_segments(shots, frames_all, out_dir, tmp, "480:864")

  tts_dir = out_dir / "tts"
  full_voice = None
  if tts_dir.exists() and list(tts_dir.glob("voice_*.*")):
    vlines = []
    for i, s in enumerate(shots):
      slot, va, sw = frames_all[i] / FPS, _find_voice(tts_dir, s["shot_id"]), tmp / f"v{i:03d}.wav"
      if va:
        subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(va),
                        "-af", f"apad=whole_dur={slot:.6f}", "-t", f"{slot:.6f}", "-ar", "48000", "-ac", "2", str(sw)], check=True)
      else:
        subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                        "-t", f"{slot:.6f}", "-ar", "48000", "-ac", "2", str(sw)], check=True)
      vlines.append(f"file '{sw.as_posix()}'")
    (tmp / "vlist.txt").write_text("\n".join(vlines), encoding="utf-8")
    full_voice = tmp / "full_voice.wav"
    subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(tmp / "vlist.txt"), "-c:a", "pcm_s16le", str(full_voice)], check=True)

  srt_path = out_dir / "字幕.srt"
  burn_sub = bool(project.get("burn_subtitles", True)) and srt_path.exists() and srt_path.stat().st_size > 10
  vf_args = []
  if burn_sub:
    esc = srt_path.as_posix().replace(":", "\\:")
    style = "FontName=Microsoft YaHei,FontSize=15,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=1.5,Shadow=0.5,Alignment=2,MarginV=58,MarginL=16,MarginR=16"
    vf_args = ["-vf", f"subtitles='{esc}':force_style='{style}'"]

  dst = archive_existing_movie(out_dir)
  if full_voice and full_voice.exists():
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listfile),
           "-stream_loop", "-1", "-i", str(bgms[0]), "-i", str(full_voice),
           "-filter_complex", "[1:a]volume=-20dB[bgm];[2:a]volume=+2dB[vox];[bgm][vox]amix=inputs=2:duration=shortest:normalize=0[aout]",
           "-map", "0:v:0", "-map", "[aout]"]
  else:
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listfile),
           "-stream_loop", "-1", "-i", str(bgms[0]), "-map", "0:v:0", "-map", "1:a:0", "-af", "volume=-16dB"]

  cmd += (vf_args + ["-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p"]) if vf_args else ["-c:v", "copy"]
  cmd += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{total_target:.3f}", str(dst)]
  subprocess.run(cmd, check=True)
  shutil.rmtree(tmp, ignore_errors=True)
  print(f"  -> 漫剧成片已合成: {dst.name}（{media_dur(dst):.2f}s）")

def main():
  try:
    work_dir = resolve_target_dir(sys.argv, COMIC_ROOT, r"projects\comic\漫剧名\第1集\project.json")
    project = load_json_tolerant(work_dir / "project.json")
    keyframes_dir, out_dir = work_dir / "keyframes", work_dir / "output"
    keyframes_dir.mkdir(exist_ok=True)
    out_dir.mkdir(exist_ok=True)

    print(f">>> 启动【竖屏漫剧全自动生产线】 | 工程目录: {work_dir.relative_to(BASE_DIR)}")
    shots = sorted(project.get("shots", []), key=lambda s: s.get("shot_id", 0))
    step1_generate_bgm(project.get("music", {}), out_dir)
    durations = step1b_generate_voices(project, shots, out_dir)
    render_keyframes(T2I_WF_PATH, project, shots, keyframes_dir, mode="comic")
    render_h3_videos(H3_WF_PATH, shots, keyframes_dir, out_dir, durations, label="漫剧视频")
    _write_comic_subtitles(shots, durations, out_dir)
    if project.get("compose", True):
      step4_compose(project, shots, durations, out_dir)
    print(f"\n漫剧全自动生产完成！成片位于: {out_dir / '成片.mp4'}")
  except Exception as e:
    print(f"\n[运行中断] {e}")
  finally:
    if sys.stdin and sys.stdin.isatty():
      input("\n按回车键退出...")

if __name__ == "__main__":
  main()
