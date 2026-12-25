"""Archived 0.10 implementation for historical regressions only.

No runtime CLI, workflow or Web production route imports this fixture.
Current launchers are separately tested against the director flow.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from ai_studio.core.comfy.client import (
    BASE_DIR,
    CFG,
    COMFY_OUTPUT_DIR,
    output_dir,
    FPS,
    batched,
    free_vram,
    load_json_tolerant,
    queue_prompts,
    resolve_target_dir,
    set_output_prefix,
    wait_for_all,
)
from ai_studio.core.project.pipeline import has_failures, print_status_summary, run_pipeline, stage_banner, temporary_work_dir
from ai_studio.core.project.schema import validate_project
from ai_studio.core.cache.voice import bind_voice, existing_voices, matching_voice as _find_voice
from ai_studio.core.media.utils import (
    concat_video_segments,
    delivery_size,
    finalize_movie,
    media_dur,
    run_ffmpeg,
    srt_time,
)
from ai_studio.core.media.tags import sanitize_music_tags
from ai_studio.core.comfy.h3_grid import H3_MAX_FRAMES
from ai_studio.core.comfy.h3_backend import select_h3_backend
from ai_studio.core.prompts.h3 import resolve_voice_mode
from ai_studio.core.prompts.lint import _estimate_speech_seconds, normalize_speaker_label
from ai_studio.core.comfy.runner import (
    render_h3_videos,
    render_keyframes,
    render_tailframes,
    run_acestep,
    target_resolution,
)
from ai_studio.core.comfy.template import find_nodes, set_params

H3_MAX_SECONDS = H3_MAX_FRAMES / FPS

ACESTEP_WF_PATH = BASE_DIR / "workflows" / "audio" / "acestep_api.json"
TTS_QWEN3_WF_PATH = BASE_DIR / "workflows" / "audio" / "tts_qwen3_api.json"
TTS_QWEN3_CUSTOM_WF_PATH = BASE_DIR / "workflows" / "audio" / "tts_qwen3_custom_api.json"
T2I_WF_PATH = BASE_DIR / "workflows" / "image" / "t2i_comic_api.json"
H3_WF_PATH = BASE_DIR / "workflows" / "video" / "h3_api.json"
H3_PIKA_WF_PATH = BASE_DIR / "workflows" / "video" / "h3_pika_ref2va_api.json"
COMIC_ROOT = BASE_DIR / "projects" / "comic"

COMIC_STAGES = (
    "生成器乐配乐",
    "多角色配音与时长对齐",
    "绘制关键帧",
    "渲染 H3 视频",
    "生成台词字幕",
    "混音与成片合成",
)


QWEN3_VOICE_DESIGN = {
    "旁白": ("成熟稳重的男声旁白，吐字清晰，富有故事感与悬念张力，语速适中偏快", 1008601),
    "男主": ("年轻冷峻的青年男声，低沉富有磁性，语气果断冷静，带有强者的压迫感", 1008602),
    "女主": ("清亮甜美的年轻女声，音色干净通透，情感细腻自然，富有表现力", 1008603),
    "反派": ("阴鸷低沉的成年男声，语气傲慢嚣张且带有狠辣感，极具戏剧冲突", 1008604),
    "萝莉": ("清脆灵动的小女孩童声，天真烂漫，音色清澈如天籁", 1008605),
    "老者": ("苍老深沉的老者男声，声音沙哑厚重，充满岁月沧桑与威严感", 1008606),
}

QWEN3_VOICE_PRESETS = {
    "旁白": "Uncle_Fu",
    "男主": "Dylan",
    "女主": "Serena",
    "反派": "Eric",
    "萝莉": "Vivian",
    "老者": "Uncle_Fu",
}


def effective_voice_presets(project: dict) -> dict:
  """project.json 的 voice_presets 覆盖脚本默认映射（配音与 lint 看同一张表）。"""
  return {**QWEN3_VOICE_PRESETS, **(project.get("voice_presets") or {})}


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
    return True
  print(stage_banner(COMIC_STAGES, "生成器乐配乐", "自动生成漫剧纯器乐配乐"))
  raw_tags = music_cfg.get("tags", "cinematic background score, dramatic atmosphere")
  tags = sanitize_music_tags(
      raw_tags,
      has_lyrics=False,
      bpm=int(music_cfg.get("bpm") or 0),
      keyscale=music_cfg.get("keyscale", ""),
  )
  ok = run_acestep(
      ACESTEP_WF_PATH,
      tags,
      "[Instrumental]",
      float(music_cfg.get("duration", 150)),
      out_dir / "bgm.flac",
      bpm=int(music_cfg.get("bpm") or 0),
      keyscale=music_cfg.get("keyscale", ""),
      use_lm=False,
      seed=music_cfg.get("seed"),
  )
  if not ok:
    print("  [警告] 未捕获到配乐输出，请检查 acestep_api.json 节点配置。")
  return bool(ok)


def _norm_speaker(spk: str) -> str:
  return normalize_speaker_label(spk)


def _select_qwen3_workflow_path(project: dict) -> Path | None:
  """优先匹配工程声明的声线模式：含 voice_presets 且无独立 voice_design 时走 CustomVoice。"""
  has_custom_design = bool(project.get("voice_design"))
  has_custom_presets = bool(project.get("voice_presets"))
  if has_custom_presets and not has_custom_design and TTS_QWEN3_CUSTOM_WF_PATH.exists():
    return TTS_QWEN3_CUSTOM_WF_PATH
  if has_custom_design and TTS_QWEN3_WF_PATH.exists():
    return TTS_QWEN3_WF_PATH
  if TTS_QWEN3_CUSTOM_WF_PATH.exists():
    return TTS_QWEN3_CUSTOM_WF_PATH
  if TTS_QWEN3_WF_PATH.exists():
    return TTS_QWEN3_WF_PATH
  return None


def _build_qwen3_workflow(base_wf: dict, sid: int, text: str, instruct: str,
                          seed: int, speaker: str = "") -> dict:
  wf = json.loads(json.dumps(base_wf))
  nodes = find_nodes(wf, "voice_custom") or find_nodes(wf, "voice_design")
  for _key, node in nodes:
    inp = node.setdefault("inputs", {})
    set_params(node, "seed", int(seed))
    set_params(node, "language", "Chinese")
    if speaker and node.get("class_type") == "Qwen3CustomVoice":
      set_params(node, "speaker", speaker)
    for field, val in (("text", text), ("instruct", instruct)):
      ref = inp.get(field)
      if isinstance(ref, list) and str(ref[0]) in wf:
        wf[str(ref[0])].setdefault("inputs", {})["text"] = val
      else:
        inp[field] = val
  set_output_prefix(wf, f"audio/tts_{sid:03d}")
  return wf


def _copy_qwen3_audio(history: dict, dst: Path) -> bool:
  for out in history.get("outputs", {}).values():
    for audio in out.get("audio") or out.get("audios") or []:
      src = (output_dir() if COMFY_OUTPUT_DIR == BASE_DIR else COMFY_OUTPUT_DIR) / audio.get("subfolder", "") / audio["filename"]
      if src.exists():
        shutil.copy2(src, dst)
        return True
  return False


def _qwen3_tts_batch(base_wf: dict, tasks: list, tts_dir: Path) -> dict:
  built = [(task[0], _build_qwen3_workflow(base_wf, *task)) for task in tasks]
  if not built:
    return {}
  submissions = {}
  for batch in batched(built):
    submissions.update(queue_prompts(batch))
  results = wait_for_all(submissions)
  outcome = {}
  for sid, _wf in built:
    result = results.get(sid) or {}
    dst = tts_dir / f"voice_{sid:03d}.flac"
    outcome[sid] = (
        result.get("status") == "success"
        and _copy_qwen3_audio(result.get("history") or {}, dst)
    )
    if not outcome[sid]:
      print(f"  [提示] 第 {sid:03d} 镜 Qwen3-TTS 失败：{result.get('error') or '未捕获到音频输出'}")
  return outcome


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


def _voice_offset(label: str, key: str) -> int:
  base = QWEN3_VOICE_DESIGN[key][1]
  if label == key:
    return base
  delta = int(hashlib.sha1(label.encode("utf-8")).hexdigest()[:6], 16) % 9000 + 1
  return base + delta * 1000


def _voice_request(shot: dict, custom_design: dict, base_seed: int,
                   custom_presets: dict | None = None) -> dict:
  sid = shot["shot_id"]
  raw_text = (shot.get("narration") or "").strip()
  speaker = (shot.get("speaker") or "").strip()
  match = re.match(r"^([^\s：:]{1,8})[：:]\s*(.+)$", raw_text)
  clean_text = match.group(2) if (match and not speaker) else raw_text
  if match and not speaker:
    speaker = match.group(1)
  key = _norm_speaker(speaker)
  instruct, _offset = QWEN3_VOICE_DESIGN[key]
  instruct = custom_design.get(speaker) or custom_design.get(key) or instruct
  emotion = (shot.get("emotion") or "").strip()
  if emotion:
    instruct += f"，当前语气情绪：{emotion}"
  presets = custom_presets or {}
  preset = str(
      presets.get(speaker) or presets.get(key) or QWEN3_VOICE_PRESETS.get(key) or ""
  ).strip()
  return {
      "sid": sid, "speaker": speaker, "key": key, "clean_text": clean_text,
      "instruct": instruct,
      "style": f"当前语气情绪：{emotion}" if emotion else "",
      "preset": preset, "seed": base_seed + _voice_offset(speaker or "旁白", key),
  }


def validate_locked_comic(project: dict) -> None:
  """Opt-in check for fixed edits with named, post-mixed VoiceDesign dialogue."""
  if not project.get("locked_comic"):
    return
  shots = project["shots"]
  durations = [shot.get("duration") for shot in shots]
  if any(type(d) not in (int, float) or not 4 <= d <= 15 for d in durations):
    raise ValueError("locked_comic: 每镜 duration 必须为 4–15 秒")
  target = (project.get("music") or {}).get("duration")
  if type(target) not in (int, float) or not (0 < target <= 180 and abs(sum(durations) - target) <= 0.01):
    raise ValueError("locked_comic: music.duration 必须等于分镜总秒数且不超过 180 秒")
  design = project.get("voice_design") or {}
  for shot in shots:
    if not str(shot.get("narration") or "").strip():
      continue
    name = str(shot.get("speaker") or "").strip()
    if not name or not isinstance(design.get(name), str) or not design[name].strip():
      raise ValueError(f"镜 {shot['shot_id']} 缺少 speaker 对应的 voice_design：{name}")
    if shot.get("lip_sync") is not False:
      raise ValueError(f"镜 {shot['shot_id']} 后期配音须显式设置 lip_sync=false")
    if (not project.get("tts_enabled", True) or project.get("voice_presets")
        or str(project.get("tts_engine", "qwen3")).lower() != "qwen3"
        or not TTS_QWEN3_WF_PATH.is_file()):
      raise ValueError("locked_comic: 需要本地 Qwen3 VoiceDesign 工作流，禁止混用预设或云端回退")


def step1b_generate_voices(project: dict, shots: list, out_dir: Path, status=None,
                           native_h3_dialogue: bool = False) -> list:
  base_durs = [float(s.get("duration", 5.0)) for s in shots]
  report = status if status is not None else {}
  if not project.get("tts_enabled", True) or not any((s.get("narration") or "").strip() for s in shots):
    return base_durs

  qwen3_wf_path = (
      _select_qwen3_workflow_path(project)
      if str(project.get("tts_engine", "qwen3")).lower() != "edge"
      else None
  )
  use_qwen3 = qwen3_wf_path is not None
  qwen3_wf = load_json_tolerant(qwen3_wf_path) if use_qwen3 else None
  engine_label = f"本地 Qwen3-TTS ({qwen3_wf_path.name})" if use_qwen3 else "云端 Edge-TTS"
  print(stage_banner(
      COMIC_STAGES, "多角色配音与时长对齐",
      f"多角色 AI 自动配音（{engine_label}）",
  ))

  tts_dir = out_dir / "tts"
  tts_dir.mkdir(exist_ok=True)
  custom_design = project.get("voice_design") or {}
  custom_presets = project.get("voice_presets") or {}
  base_seed = int(project.get("voice_seed") or 880000)
  aligned, used_gpu = [], False
  native_slots = _native_dialogue_slots(project, shots) if native_h3_dialogue else set()

  needs = []
  for shot in shots:
    sid = shot["shot_id"]
    if not str(shot.get("narration") or "").strip() or sid in native_slots:
      continue
    if _find_voice(tts_dir, project, shot):
      continue
    if existing_voices(tts_dir, sid):
      raise RuntimeError(f"镜 {sid} 的已有音轨未绑定或与当前台词/说话人不符，已保留且不会覆盖。"
                         f"请先核听，确认是当前版本后运行 python -m ai_studio.cli.run_comic <项目> --confirm-voice {sid}；"
                         "若不是，请移走旧文件。")
    needs.append(_voice_request(shot, custom_design, base_seed, custom_presets))
  qwen3_results = {}
  if use_qwen3 and qwen3_wf and needs:
    print(f"  -> 批量提交 {len(needs)} 个本地 Qwen3-TTS 任务")
    qwen3_results = _qwen3_tts_batch(
        qwen3_wf,
        [(r["sid"], r["clean_text"], r["instruct"], r["seed"], r["preset"]) for r in needs],
        tts_dir,
    )
    used_gpu = any(qwen3_results.values())

  for shot in shots:
    sid, orig_dur = shot["shot_id"], float(shot.get("duration", 5.0))
    if not (shot.get("narration") or "").strip():
      aligned.append(orig_dur)
      continue

    request = _voice_request(shot, custom_design, base_seed, custom_presets)
    audio_file = _find_voice(tts_dir, project, shot)
    if qwen3_results.get(sid):
      candidate = tts_dir / f"voice_{sid:03d}.flac"
      if candidate.is_file() and candidate.stat().st_size > 0:
        bind_voice(candidate, project, shot)
        audio_file = candidate
        report[f"配音_{sid}"] = "success"
        print(f"  -> 第 {sid:03d} 镜本地配音已保存 [{request['speaker'] or '旁白'}]")

    if sid in native_slots:
      report[f"配音_{sid}"] = "native"
      if not audio_file:
        estimate, desc = _estimate_speech_seconds(request["clean_text"])
        need = max(orig_dur, round(estimate + 0.35, 2))
        aligned.append(need)
        print(
            f"  -> 第 {sid:03d} 镜由 H3 原生生成对白与口型，按{desc}估算时长 {need:.2f}s；"
            "跳过外部 TTS。"
        )
        continue
      print(f"  -> 第 {sid:03d} 镜由 H3 原生生成对白与口型，已有 TTS 仅用于时长参考。")

    if not audio_file and project.get("locked_comic"):
      raise RuntimeError(f"镜 {sid} 本地配音缺失，已阻止云端回退")
    if not audio_file:
      try:
        import edge_tts  # noqa: F401
      except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "edge-tts"], check=False)
      try:
        voice, rate, pitch = EDGE_VOICE_MAP[request["key"]]
        dst = tts_dir / f"voice_{sid:03d}.mp3"
        print(f"  正在云端合成第 {sid:03d} 镜 [{request['speaker'] or '旁白'}]: {request['clean_text']}")
        asyncio.run(_edge_tts_one(request["clean_text"], voice, rate, pitch, dst))
        bind_voice(dst, project, shot)
        audio_file = dst
        report[f"配音_{sid}"] = "fallback" if (use_qwen3 and qwen3_wf) else "success"
      except Exception as exc:
        print(f"  [警告] 第 {sid:03d} 镜配音失败: {exc}")
        report[f"配音_{sid}"] = "failed"

    if audio_file and audio_file.exists():
      need = max(orig_dur, round(media_dur(audio_file) + 0.35, 2))
      if project.get("locked_comic") and need > orig_dur:
        raise ValueError(f"镜 {sid} 配音含尾留需 {need:.2f}s，超出锁定镜长 {orig_dur}s")
      if need > H3_MAX_SECONDS:
        print(
            f"  [提示] 第 {sid:03d} 镜配音需 {need:.2f}s，超过 H3 训练上限 {H3_MAX_SECONDS:.0f}s，"
            "视频将按上限渲染并定格补齐；请拆分旁白。"
        )
      aligned.append(need)
    else:
      aligned.append(orig_dur)

  if used_gpu:
    free_vram()
  return aligned


def _write_comic_subtitles(shots: list, durations: list, out_dir: Path, project: dict | None = None):
  subtitles, srt_lines, tts_dir = [], [], out_dir / "tts"
  t, idx = 0.0, 1
  for i, shot in enumerate(shots):
    dur = float(durations[i])
    text = re.sub(r"^[^\s：:]{1,8}[：:]\s*", "", (shot.get("narration") or "").strip())
    subtitles.append(text)
    if text:
      vp = _find_voice(tts_dir, project or {}, shot)
      estimate, _desc = _estimate_speech_seconds(text)
      sub_dur = min(dur, media_dur(vp) + 0.15) if vp else min(dur, estimate + 0.15)
      srt_lines += [str(idx), f"{srt_time(t)} --> {srt_time(t + max(0.5, sub_dur))}", text, ""]
      idx += 1
    t += dur
  (out_dir / "字幕台词.txt").write_text("\n".join(subtitles), encoding="utf-8")
  (out_dir / "字幕.srt").write_text("\n".join(srt_lines), encoding="utf-8")


def _native_dialogue_slots(project: dict, shots: list) -> set:
  """On-screen dialogue stays on H3's native FL2VA audio track."""
  return {
      s["shot_id"] for s in shots
      if resolve_voice_mode(project, s)[0] == "r2v"
      and (s.get("narration") or "").strip()
  }


def _build_ambience_track(shots: list, frames_all: list, out_dir: Path, tmp: Path,
                          muted: set = frozenset(), native_dialogue: set = frozenset(),
                          ambience_gain_db: float = -18.0):
  lines, with_audio, muted_count = [], 0, 0
  for i, s in enumerate(shots):
    slot = frames_all[i] / FPS
    src = out_dir / f"shot_{s['shot_id']:03d}.mp4"
    dst = tmp / f"amb{i:03d}.wav"
    ok = False
    if s["shot_id"] in muted:
      muted_count += 1
    elif src.is_file():
      try:
        gain = 0.0 if s["shot_id"] in native_dialogue else float(ambience_gain_db)
        run_ffmpeg([
            "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn",
            "-af", f"volume={gain:g}dB,apad=whole_dur={slot:.6f}", "-t", f"{slot:.6f}",
            "-ar", "48000", "-ac", "2", str(dst),
        ], check=True)
        ok = True
        with_audio += 1
      except Exception:
        ok = False
    if not ok:
      run_ffmpeg([
          "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
          "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{slot:.6f}", str(dst),
      ], check=True)
    lines.append(f"file '{dst.as_posix()}'")
  if not with_audio:
    return None
  (tmp / "alist.txt").write_text("\n".join(lines), encoding="utf-8")
  track = tmp / "full_ambience.wav"
  run_ffmpeg([
      "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
      "-i", str(tmp / "alist.txt"), "-c:a", "pcm_s16le", str(track),
  ], check=True)
  print(f"  -> 已混入 {with_audio}/{len(shots)} 镜的 H3 原生音轨")
  if muted_count:
    print(f"  -> {muted_count} 个后期 TTS 镜头的 H3 原生音轨已静音，避免对白重复")
  return track


def step4_compose(project: dict, shots: list, durations: list, out_dir: Path,
                  backend: str = "pika_h3_ref2va"):
  bgms = sorted(out_dir.glob("bgm.*"))
  if not bgms or any(not (out_dir / f"shot_{s['shot_id']:03d}.mp4").exists() for s in shots):
    raise RuntimeError("缺少 BGM 或部分镜头视频，无法合成漫剧成片")

  print(stage_banner(COMIC_STAGES, "混音与成片合成", "音画对齐 + 混音 + 硬字幕烧录成片"))
  frames_all = [max(1, int(round(float(durations[i]) * FPS))) for i in range(len(shots))]
  total_target = sum(frames_all) / FPS
  bgm_dur = media_dur(bgms[0])
  leftover = bgm_dur - total_target
  fade_tail = leftover > 5.0
  if fade_tail:
    print(
        f"  [警告] 配乐 {bgm_dur:.1f}s 比成片目标 {total_target:.1f}s 长 {leftover:.1f}s，"
        "结尾将被截断；已加 2.5s 淡出。"
    )
  fade_suffix = ""
  fade_af = ""
  fade_label = "[aout]"
  if fade_tail:
    st = max(0.0, total_target - 2.5)
    fade_suffix = f";[aout]afade=t=out:st={st:.3f}:d=2.5[aoutf]"
    fade_af = f",afade=t=out:st={st:.3f}:d=2.5"
    fade_label = "[aoutf]"
  with temporary_work_dir(out_dir / "_compose") as tmp:
    tmp_movie = tmp / "成片.mp4"
    video_wf = H3_WF_PATH if backend == "pi_h3_fl2va" else H3_PIKA_WF_PATH
    target_size = delivery_size(
        project, "comic", video_wf, target_resolution(video_wf) or (480, 864)
    )
    listfile = concat_video_segments(shots, frames_all, out_dir, tmp, target_size)

    tts_dir = out_dir / "tts"
    native_dialogue = (
        _native_dialogue_slots(project, shots)
        if backend == "pi_h3_fl2va" else set()
    )
    tts_overlay = {
        s["shot_id"]: source for s in shots if s["shot_id"] not in native_dialogue
        and (source := _find_voice(tts_dir, project, s)) is not None
    }
    full_voice = None
    if tts_dir.exists() and tts_overlay:
      vlines = []
      for i, s in enumerate(shots):
        slot = frames_all[i] / FPS
        va = tts_overlay.get(s["shot_id"])
        sw = tmp / f"v{i:03d}.wav"
        if va:
          run_ffmpeg([
              "-y", "-hide_banner", "-loglevel", "error", "-i", str(va),
              "-af", f"apad=whole_dur={slot:.6f}", "-t", f"{slot:.6f}", "-ar", "48000", "-ac", "2", str(sw),
          ], check=True)
        else:
          run_ffmpeg([
              "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
              "-t", f"{slot:.6f}", "-ar", "48000", "-ac", "2", str(sw),
          ], check=True)
        vlines.append(f"file '{sw.as_posix()}'")
      (tmp / "vlist.txt").write_text("\n".join(vlines), encoding="utf-8")
      full_voice = tmp / "full_voice.wav"
      run_ffmpeg([
          "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
          "-i", str(tmp / "vlist.txt"), "-c:a", "pcm_s16le", str(full_voice),
      ], check=True)

    ambience = None
    ambience_muted = set(tts_overlay)
    if not project.get("h3_ambience", True):
      ambience_muted = {s["shot_id"] for s in shots} - native_dialogue
    if project.get("h3_ambience", True) or native_dialogue:
      ambience = _build_ambience_track(
          shots, frames_all, out_dir, tmp,
          muted=ambience_muted,
          native_dialogue=native_dialogue,
          ambience_gain_db=float(project.get("h3_ambience_gain_db", -18)),
      )
    # _build_ambience_track applies per-shot gains so native dialogue stays audible
    # while ordinary H3 room tone remains quiet.
    amb_gain = 0.0

    srt_path = out_dir / "字幕.srt"
    burn_sub = bool(project.get("burn_subtitles", True)) and srt_path.exists() and srt_path.stat().st_size > 10
    vf_args = []
    if burn_sub:
      esc = srt_path.as_posix().replace(":", "\\:")
      style = "FontName=Microsoft YaHei,FontSize=15,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=1.5,Shadow=0.5,Alignment=2,MarginV=58,MarginL=16,MarginR=16"
      vf_args = ["-vf", f"subtitles='{esc}':force_style='{style}'"]

    if full_voice and full_voice.exists():
      if ambience and ambience.exists():
        cmd = [
            "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
            "-i", str(listfile), "-stream_loop", "-1", "-i", str(bgms[0]),
            "-i", str(full_voice), "-i", str(ambience),
            "-filter_complex",
            f"[1:a]volume=-20dB[bgm];[2:a]volume=+2dB[vox];[3:a]volume={amb_gain:g}dB[amb];"
            f"[bgm][vox][amb]amix=inputs=3:duration=shortest:normalize=0[aout]{fade_suffix}",
            "-map", "0:v:0", "-map", fade_label,
        ]
      else:
        cmd = [
            "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
            "-i", str(listfile), "-stream_loop", "-1", "-i", str(bgms[0]), "-i", str(full_voice),
            "-filter_complex",
            f"[1:a]volume=-20dB[bgm];[2:a]volume=+2dB[vox];[bgm][vox]amix=inputs=2:duration=shortest:normalize=0[aout]{fade_suffix}",
            "-map", "0:v:0", "-map", fade_label,
        ]
    else:
      if ambience and ambience.exists():
        cmd = [
            "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
            "-i", str(listfile), "-stream_loop", "-1", "-i", str(bgms[0]), "-i", str(ambience),
            "-filter_complex",
            f"[1:a]volume=-16dB[bgm];[2:a]volume={amb_gain:g}dB[amb];"
            f"[bgm][amb]amix=inputs=2:duration=shortest:normalize=0[aout]{fade_suffix}",
            "-map", "0:v:0", "-map", fade_label,
        ]
      else:
        cmd = [
            "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
            "-i", str(listfile), "-stream_loop", "-1", "-i", str(bgms[0]),
            "-map", "0:v:0", "-map", "1:a:0", "-af", "volume=-16dB" + fade_af,
        ]

    cmd += (vf_args + ["-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p"]) if vf_args else ["-c:v", "copy"]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{total_target:.3f}", str(tmp_movie)]
    run_ffmpeg(cmd, check=True)
    final = finalize_movie(tmp_movie, out_dir)
  print(f"  -> 漫剧成片已合成: {final.name}（{media_dur(final):.2f}s）")


def _parse_comic_args(argv: list[str]) -> int | None:
  """Validate the full command before resolving a project or starting production."""
  args = argv[1:]
  usage = "用法：python -m ai_studio.cli.run_comic [项目] 或 python -m ai_studio.cli.run_comic <项目> --confirm-voice 镜号"
  if args and args[0].startswith("-"):
    raise ValueError(usage)
  if len(args) <= 1:
    return None
  if len(args) != 3 or args[1] != "--confirm-voice":
    raise ValueError(usage)
  try:
    sid = int(args[2])
  except ValueError as exc:
    raise ValueError(f"{usage}（镜号须为正整数）") from exc
  if sid <= 0:
    raise ValueError(f"{usage}（镜号须为正整数）")
  return sid


def _legacy_main():
  try:
    confirm_sid = _parse_comic_args(sys.argv)
  except ValueError as exc:
    print(f"[运行中断] {exc}")
    sys.exit(1)

  from ai_studio.core.review.quality import QualityPending, enabled as quality_enabled, validate_quality_project, ensure_storyboard_review
  logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
  state, exit_code = {}, 0
  try:
    work_dir = resolve_target_dir(sys.argv[:2], COMIC_ROOT, r"projects\comic\漫剧名\第1集\project.json")
    project_path = work_dir / "project.json"
    project = load_json_tolerant(project_path)
    validate_quality_project(project, work_dir)
    backend, video_mode = select_h3_backend(project, CFG)
    video_wf_path = H3_PIKA_WF_PATH if video_mode == "pika_ref2va" else H3_WF_PATH
    validate_project(
        project, str(project_path),
        voice_durations={s["shot_id"]: media_dur(path) for s in project.get("shots", [])
                         if isinstance(s, dict) and type(s.get("shot_id")) is int
                         and (path := _find_voice(work_dir / "output" / "tts", project, s))},
        voice_presets=effective_voice_presets(project),
        video_mode=video_mode, production_kind="comic",
    )
    validate_locked_comic(project)
    if confirm_sid is not None:
      sid = confirm_sid
      shot = next((s for s in project["shots"] if s["shot_id"] == sid), None)
      sources = existing_voices(work_dir / "output" / "tts", sid)
      if not shot or not str(shot.get("narration") or "").strip() or len(sources) != 1:
        raise ValueError("确认音轨需要当前带台词的镜头，且该镜只保留一个待绑定音频文件")
      if media_dur(sources[0]) <= 0:
        raise ValueError(f"无法读取已有音轨：{sources[0].name}")
      bind_voice(sources[0], project, shot)
      print(f"已确认 {sources[0].name} 对应当前第 {sid} 镜台词；未修改音频。")
      return
    keyframes_dir, out_dir = work_dir / "keyframes", work_dir / "output"
    keyframes_dir.mkdir(exist_ok=True)
    out_dir.mkdir(exist_ok=True)

    print(
        f">>> 启动【竖屏漫剧全自动生产线】 | 视频后端: {backend} | "
        f"工程目录: {work_dir.relative_to(BASE_DIR) if work_dir.is_relative_to(BASE_DIR) else work_dir}"
    )

    def ordered_shots(validated):
      return sorted(validated.get("shots", []), key=lambda s: s.get("shot_id", 0))

    def bgm(validated, state):
      if not step1_generate_bgm(validated.get("music", {}), out_dir):
        raise RuntimeError("配乐生成失败：未捕获到有效音频输出")

    def voices(validated, state):
      state["durations"] = step1b_generate_voices(
          validated, ordered_shots(validated), out_dir,
          status=state.setdefault("status", {}),
          native_h3_dialogue=backend == "pi_h3_fl2va",
      )
      if quality_enabled(validated):
        (out_dir / "镜头时长.json").write_text(
            json.dumps(state["durations"], ensure_ascii=False, indent=2), encoding="utf-8")

    def frames(validated, state):
      ordered = ordered_shots(validated)
      first = render_keyframes(T2I_WF_PATH, validated, ordered, keyframes_dir, mode="comic")
      state.setdefault("status", {}).update({f"首帧_{sid}": v for sid, v in first.items()})
      if backend == "pi_h3_fl2va":
        tail = render_tailframes(T2I_WF_PATH, validated, ordered, keyframes_dir, mode="comic")
        state.setdefault("status", {}).update({f"尾帧_{sid}": v for sid, v in tail.items()})

    def videos(validated, state):
      ensure_storyboard_review(validated, work_dir, state["durations"])
      result = render_h3_videos(
          video_wf_path, ordered_shots(validated), keyframes_dir, out_dir,
          state["durations"], label="漫剧视频", project=validated,
          video_mode=video_mode,
      )
      state.setdefault("status", {}).update({f"视频_{sid}": v for sid, v in result.items()})

    def subtitles(validated, state):
      _write_comic_subtitles(ordered_shots(validated), state["durations"], out_dir, validated)

    def compose(validated, state):
      if validated.get("compose", True):
        step4_compose(
            validated, ordered_shots(validated), state["durations"], out_dir,
            backend=backend,
        )

    callbacks = {
        "生成器乐配乐": bgm,
        "多角色配音与时长对齐": voices,
        "绘制关键帧": frames,
        "渲染 H3 视频": videos,
        "生成台词字幕": subtitles,
        "混音与成片合成": compose,
    }
    run_pipeline(
        project,
        [(name, callbacks[name]) for name in COMIC_STAGES],
        str(project_path), state=state, video_mode=video_mode, production_kind="comic",
    )
    print_status_summary(state)
    if has_failures(state):
      exit_code = 1
      print("\n[完成但有失败] 请查看上方逐镜状态后重跑失败镜头。")
    else:
      print(f"\n漫剧全自动生产完成！成片位于: {out_dir / '成片.mp4'}")
  except QualityPending as e:
    exit_code = 2
    print(f"\n[待审核] {e}")
    print_status_summary(state)
  except Exception as e:
    exit_code = 1
    print(f"\n[运行中断] {e}")
    print_status_summary(state)
  finally:
    if sys.stdin and sys.stdin.isatty():
      input("\n按回车键退出...")
  if exit_code:
    sys.exit(exit_code)
