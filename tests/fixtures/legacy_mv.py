"""Archived 0.10 implementation for historical regressions only.

No runtime CLI, workflow or Web production route imports this fixture.
Current launchers are separately tested against the director flow.
"""
import difflib
import json
import logging
import math
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from ai_studio.core.comfy.client import BASE_DIR, CFG, FPS, load_json_tolerant, resolve_target_dir
from ai_studio.core.prompts.h3 import mv_mix_frames, pika_mv_audio_relations
from ai_studio.core.comfy.h3_backend import select_mv_backend
from ai_studio.core.comfy.runner.mv_endpoints import mv_soundtrack, prepare_mv_graph, validate_mv_slots, freeze_mv_soundtrack
from ai_studio.core.project.pipeline import has_failures, print_status_summary, run_pipeline, stage_banner, temporary_work_dir
from ai_studio.core.project.schema import validate_project
from ai_studio.core.media.utils import (
    concat_video_segments,
    delivery_size,
    finalize_movie,
    lrc_time,
    run_ffmpeg,
    media_dur,
    srt_time,
    tail_silence,
)
from ai_studio.core.media.tags import sanitize_music_tags as _sanitize_music_tags
from ai_studio.core.comfy.runner import render_h3_videos, render_keyframes, render_tailframes, run_acestep, target_resolution

ACESTEP_WF_PATH = BASE_DIR / "workflows" / "audio" / "acestep_api.json"
T2I_WF_PATH = BASE_DIR / "workflows" / "image" / "t2i_mv_api.json"
H3_WF_PATH = BASE_DIR / "workflows" / "video" / "h3_api_mv.json"
H3_FL2VA_WF_PATH = BASE_DIR / "workflows" / "video" / "production_mv_fl2va_api.json"
H3_PIKA_WF_PATH = BASE_DIR / "workflows" / "video" / "h3_pika_ref2va_mv_api.json"
MV_ROOT = BASE_DIR / "projects" / "mv"

# 唯一的阶段声明表：编号打印与实际执行顺序都从这里派生。
MV_STAGES = (
    "生成完整歌曲",
    "歌曲收尾质检",
    "音轨精修与音画对轴",
    "绘制首帧",
    "渲染 H3 视频",
    "字幕与成片合成",
)

# 官方把歌词里的括号（半角与中文全角）当背景和声，不是器乐说明；用户写成的独立说明行需剔除。
_PARENTHETICAL_INSTRUCTION_RE = re.compile(
    r"^\s*[(（](instrumental[^)）]*|inst|no vocals[^)）]*)[)）]\s*$", re.IGNORECASE
)


def _clean_lyrics(lyrics: str) -> str:
  """剔除用户写成的独立器乐说明行，避免被 ACE-Step 当背景和声唱出。"""
  lines = [line for line in lyrics.splitlines() if not _PARENTHETICAL_INSTRUCTION_RE.match(line)]
  return "\n".join(lines)


def _estimate_song_duration(
    lyrics: str, req_duration: float, intro_target: float, outro_target: float
) -> float:
  clean_lines = [
      l.strip() for l in lyrics.splitlines()
      if l.strip() and not l.strip().startswith(("[", "(", "（"))
  ]
  zh_chars = len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", "".join(clean_lines)))
  if zh_chars < 30:
    return float(req_duration)
  budget = round(zh_chars / 2.7 + intro_target + outro_target, 1)
  if req_duration < budget:
    print(
        f"  [智能留白] 歌词 {zh_chars} 字 + 前奏 {intro_target:.0f}s + 尾奏 {outro_target:.0f}s "
        f"至少需 {budget:.0f}s，生歌时长自动上调: {req_duration}s -> {budget:.0f}s"
    )
    return budget
  if req_duration > budget + 22.0:
    print(f"  [智能防乱补] 歌词 {zh_chars} 字，生歌时长自动收敛: {req_duration}s -> {budget:.0f}s")
    return budget
  return float(req_duration)


def _merge_and_clean_tags(music_cfg: dict, has_lyrics: bool, bpm: int, keyscale: str) -> str:
  """合并 tags 与 tags_extra 后统一执行官方标签净化与去重，防止夹带互斥词或稀释权重。"""
  raw_tags = str(music_cfg.get("tags", "") or "").strip()
  tail = str(music_cfg.get("tags_extra", "clean ending, tight arrangement") or "").strip()
  merged = f"{raw_tags}, {tail}".strip(", ") if (raw_tags and tail) else (raw_tags or tail)
  sanitized = _sanitize_music_tags(merged, has_lyrics, bpm, keyscale)

  seen: set[str] = set()
  deduped: list[str] = []
  for item in sanitized.split(","):
    clean_item = item.strip()
    low = clean_item.lower()
    if clean_item and low not in seen:
      seen.add(low)
      deduped.append(clean_item)
  return ", ".join(deduped)


def step1_generate_song(music_cfg: dict, out_dir: Path):
  lyrics = music_cfg.get("lyrics", "")
  bpm = int(music_cfg.get("bpm") or 0)
  keyscale = music_cfg.get("keyscale", "")
  norm_lyrics = _clean_lyrics(lyrics.strip())
  full_tags = _merge_and_clean_tags(music_cfg, bool(norm_lyrics), bpm, keyscale)
  duration = float(music_cfg["duration"]) if music_cfg.get("fixed_duration") else _estimate_song_duration(
      lyrics,
      float(music_cfg.get("duration", 150)),
      float(music_cfg.get("intro_target", 8.0)),
      float(music_cfg.get("outro_target", 7.0)),
  )

  if lyrics:
    (out_dir / "完整歌词.txt").write_text(
        f"【曲风标签】\n{full_tags}\n\n【完整歌词】\n{lyrics}\n", encoding="utf-8"
    )

  if [p for p in sorted(out_dir.glob("song.*")) if not p.stem.endswith("_clean")]:
    print(">>> 检测到已存在歌曲文件 song.*，跳过重复生成。")
    return True

  print(stage_banner(MV_STAGES, "生成完整歌曲", "一次性原生编曲生成完整歌曲"))
  if norm_lyrics:
    # 空结构标记即器乐段；官方把歌词里的括号当背景和声，故不注入且会剔除独立的器乐说明行。
    if "[intro]" not in norm_lyrics.lower():
      norm_lyrics = "[Intro]\n\n" + norm_lyrics
    if "[outro]" not in norm_lyrics.lower():
      norm_lyrics += "\n\n[Outro]"
  elif lyrics.strip():
    print(
        "  [警告] 歌词剔除器乐说明行后为空，ACE-Step 将生成纯器乐；"
        "MV 的歌词对轴与歌词行数校验不再适用，请确认是否为预期。"
    )

  ok = run_acestep(
      ACESTEP_WF_PATH,
      full_tags,
      norm_lyrics,
      duration,
      out_dir / "song.flac",
      bpm=bpm,
      keyscale=keyscale,
      use_lm=True,
      seed=music_cfg.get("seed"),
  )
  if not ok:
    print("  [警告] 未捕获到音频输出，请检查 acestep_api.json 节点配置。")
  return bool(ok)


def step1c_qc_song(music_cfg: dict, out_dir: Path, max_retry: int = 2):
  """Inspect, never replace, the source. A failed check stops later stages."""
  songs = [p for p in sorted(out_dir.glob("song.*")) if p.is_file()]
  if not songs:
    raise RuntimeError("缺少已有歌曲文件，无法检查收尾")
  tail = tail_silence(songs[0])
  if not math.isfinite(tail) or tail < 0:
    raise RuntimeError("歌曲收尾检测结果无效，已停止，原音轨未更改")
  if tail > 3.0:
    raise RuntimeError(f"歌曲尾部静音 {tail:.2f}s，已停止；原音轨和已有精修版均保留。"
                       "请检查源音轨后再继续。")
  print(f"  -> 歌曲收尾检查通过（尾部静音 {tail:.2f}s）")


def _trim_audio_by_asr(
    audio: Path, segs: list, out_dir: Path, max_intro: float, tail_pad: float, intro_keep: float
) -> tuple:
  total = media_dur(audio)
  if total <= 0:
    return audio, 0.0
  real_segs = [
      s for s in segs
      if len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", s.get("subtitle_text", ""))) >= 2
  ] or segs
  first_start = min(float(s.get("start_time", 0) or 0) for s in real_segs) if real_segs else 0.0
  last_end = max(float(s.get("end_time", 0) or 0) for s in real_segs) if real_segs else total

  trim_start = max(0.0, first_start - intro_keep) if first_start > max_intro else 0.0
  trim_end = min(total, last_end + tail_pad) if (last_end > 15.0 and (total - last_end) > 7.5) else total

  clean_dur = trim_end - trim_start
  if clean_dur <= 0:
    raise ValueError("音轨裁剪区间无效，保留上次精修音轨")
  cleaned = out_dir / f"{audio.stem}_clean.flac"
  af = []
  if trim_start > 0.5:
    af.append("afade=t=in:st=0:d=1.5")
  af.append(f"afade=t=out:st={max(0.0, clean_dur - 2.5):.3f}:d=2.5")

  # Stage first so a short write or FFmpeg failure cannot truncate the last edit.
  with temporary_work_dir(out_dir / "_audio_edit", preserve_on_error=False) as scratch:
    candidate = scratch / cleaned.name
    run_ffmpeg(
        [
            "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{trim_start:.3f}", "-i", str(audio), "-t", f"{clean_dur:.3f}",
            "-af", ",".join(af), "-c:a", "flac", str(candidate),
        ],
        check=True,
    )
    if not candidate.is_file() or media_dur(candidate) <= 0:
      raise RuntimeError("精修音轨无效，保留上次有效版本")
    candidate.replace(cleaned)
  print(
      f"  -> [智能音轨精修] 首句 {first_start:.2f}s / 末句 {last_end:.2f}s | "
      f"裁头 {trim_start:.2f}s，裁尾 {total - trim_end:.2f}s，已加 2.5s 平滑淡出（总长 {clean_dur:.2f}s）"
  )
  return cleaned, trim_start


def _asr_lines(audio: Path, out_dir: Path) -> list:
  cache = out_dir / "_asr_segs.json"
  try:
    if cache.exists():
      c = json.loads(cache.read_text(encoding="utf-8"))
      if abs(float(c.get("mtime", 0)) - Path(audio).stat().st_mtime) < 1.0:
        return c.get("segments") or []
  except Exception:
    pass
  exe = shutil.which("mediakit-cli")
  if not exe:
    return []
  wav = out_dir / "_asr.wav"
  run_ffmpeg(
      ["-y", "-hide_banner", "-loglevel", "error", "-i", str(audio),
       "-ac", "1", "-ar", "16000", str(wav)],
      check=True,
  )
  sub = subprocess.run(
      [exe, "video", "asr-subtitles", "--audio-url", str(wav),
       "--content-type", "singing", "--language", "cmn-Hans-CN"],
      capture_output=True, text=True, errors="ignore",
  )
  try:
    tid = json.loads(sub.stdout)["task_id"]
    q = subprocess.run(
        [exe, "shared", "query-task", "--task-id", tid, "--poll-complete"],
        capture_output=True, text=True, errors="ignore",
    )
    segs = json.loads(q.stdout).get("subtitles") or []
    cache.write_text(
        json.dumps({"mtime": Path(audio).stat().st_mtime, "segments": segs}, ensure_ascii=False),
        encoding="utf-8",
    )
    return segs
  except Exception:
    return []


def _align_lyrics(lyrics: list, segs: list, total: float) -> list:
  norm = lambda s: re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", s)
  lines, texts = [norm(x) for x in lyrics], [norm(s.get("subtitle_text", "")) for s in segs]
  n, m = len(lines), len(segs)
  if not n or not m or not any(texts):
    return []

  def score(i, k, j):
    cand, seg_t = "".join(lines[i:i + k]), texts[j]
    if not cand or not seg_t:
      return -9.0
    s = difflib.SequenceMatcher(None, cand, seg_t).ratio() * 0.65 + (
        min(len(cand), len(seg_t)) / max(1, max(len(cand), len(seg_t)))
    ) * 0.35
    return s if s >= 0.40 else -9.0

  NEG = -1e9
  dp, bk = [[NEG] * (m + 1) for _ in range(n + 1)], [[None] * (m + 1) for _ in range(n + 1)]
  dp[0][0] = 0.0
  for i in range(n + 1):
    for j in range(m + 1):
      cur = dp[i][j]
      if cur <= NEG / 2:
        continue
      if j < m and cur > dp[i][j + 1]:
        dp[i][j + 1], bk[i][j + 1] = cur, (i, j, "skip_seg")
      if i < n and cur - 0.12 > dp[i + 1][j]:
        dp[i + 1][j], bk[i + 1][j] = cur - 0.12, (i, j, "skip_line")
      if i < n and j < m:
        for k in (1, 2, 3):
          if i + k <= n:
            sc = score(i, k, j)
            if sc > -8 and cur + sc > dp[i + k][j + 1]:
              dp[i + k][j + 1], bk[i + k][j + 1] = cur + sc, (i, j, ("match", k))

  end_i = max(range(n + 1), key=lambda x: dp[x][m])
  matches, i, j = [], (end_i if dp[end_i][m] > NEG / 2 else 0), m
  while (i > 0 or j > 0) and bk[i][j]:
    pi, pj, act = bk[i][j]
    if isinstance(act, tuple):
      matches.append((pi, act[1], pj))
    i, j = pi, pj
  matches.reverse()

  starts = [None] * n
  for li, k, si in matches:
    st = float(segs[si].get("start_time", 0) or 0)
    en = max(st + 1.0, float(segs[si].get("end_time", st + 1) or st + 1))
    chars = [max(1, len(lines[j])) for j in range(li, li + k)]
    acc, t = sum(chars), st
    for j, c in zip(range(li, li + k), chars):
      starts[j] = t
      t += (en - st) * c / acc

  known = [j for j in range(n) if starts[j] is not None]
  if not known:
    return []
  limit = (total - 0.3) if total > 0 else max(float(segs[-1].get("end_time", 0) or 0), 1.0) + 1.0
  for j in range(n):
    if starts[j] is not None:
      continue
    prev = max([k for k in known if k < j], default=None)
    nxt = min([k for k in known if k > j], default=None)
    if prev is None:
      starts[j] = max(0.0, starts[nxt] - 3.0 * (nxt - j)) if nxt is not None else 0.0
    elif nxt is None:
      starts[j] = starts[prev] + max(0.6, limit - starts[prev]) * (j - prev) / ((n - 1 - prev) or 1)
    else:
      starts[j] = starts[prev] + (starts[nxt] - starts[prev]) * (j - prev) / (nxt - prev)

  for j in range(1, n):
    starts[j] = max(starts[j], starts[j - 1] + 0.45)
  if limit > 0 and starts[-1] > limit:
    starts = [s * (limit / starts[-1]) for s in starts]

  u = [s - idx * 2.2 for idx, s in enumerate(starts)]
  vals, wts = [], []
  for v in u:
    vals.append(v)
    wts.append(1.0)
    while len(vals) > 1 and vals[-2] > vals[-1]:
      w = wts[-2] + wts[-1]
      vals[-2:] = [(vals[-2] * wts[-2] + vals[-1] * wts[-1]) / w]
      wts[-2:] = [w]
  out = [v for v, w in zip(vals, wts) for _ in range(int(round(w)))]
  t_arr = [max(0.05, o + idx * 2.2) for idx, o in enumerate(out[:n])]
  if t_arr[-1] > total - 1.2 > 0:
    t_arr = [x * (total - 1.2) / t_arr[-1] for x in t_arr]
  return t_arr


def _shot_durations(shots: list, starts: list, total: float) -> list[float]:
  """Interpolate cuts between timed lyric shots while covering the complete track."""
  if not shots or not math.isfinite(total) or total <= 0:
    raise ValueError("音轨总时长或镜头列表无效")
  weights = [float(shot.get("duration", 4)) for shot in shots]
  if any(not math.isfinite(w) or w <= 0 for w in weights):
    raise ValueError("分镜权重必须是有限正数")
  anchors = [(0, 0.0)]
  if starts:
    sung = [i for i, s in enumerate(shots) if str(s.get("narration") or "").strip()]
    if len(sung) != len(starts):
      raise ValueError("ASR 对齐行数与有词镜头不匹配")
    for i, start in zip(sung, starts):
      if i == 0:  # No authored intro shot: first shot includes the lead-in.
        continue
      if not math.isfinite(start) or not anchors[-1][1] < start < total:
        # Unusable timestamps should not create zero or negative video segments.
        print("  [警告] 歌词对齐时间不适用，按编排时长比例分配全部镜头")
        anchors = [(0, 0.0)]
        break
      anchors.append((i, start))
  anchors.append((len(shots), total))
  durs = []
  for (left, t0), (right, t1) in zip(anchors, anchors[1:]):
    group = weights[left:right]
    norm = sum(group)
    durs.extend((t1 - t0) * w / norm for w in group)
  durs[-1] += total - sum(durs)
  if len(durs) != len(shots) or any(not math.isfinite(d) or d <= 0 for d in durs) or not math.isclose(
      sum(durs), total, rel_tol=1e-12, abs_tol=1e-9):
    raise ValueError("音画对轴失败：镜数、时长或总长不一致")
  return durs


def step1b_prepare(project: dict, out_dir: Path):
  music_cfg = project.get("music", {})
  shots = sorted(project.get("shots", []), key=lambda s: s.get("shot_id", 0))
  songs = [p for p in sorted(out_dir.glob("song.*")) if not p.stem.endswith("_clean")]
  if not songs:
    return None, [float(s.get("duration", 4)) for s in shots]

  lyrics = [
      l.strip() for l in (music_cfg.get("lyrics") or "").splitlines()
      if l.strip() and not l.strip().startswith(("[", "(", "（"))
  ]
  segs = _asr_lines(songs[0], out_dir) if lyrics else []
  audio = songs[0]
  if segs:
    audio, off = _trim_audio_by_asr(
        audio, segs, out_dir,
        float(music_cfg.get("max_intro", 14.0)),
        float(music_cfg.get("tail_pad", 4.5)),
        float(music_cfg.get("intro_keep", 7.5)),
    )
    segs = [
        dict(s, start_time=max(0.0, float(s.get("start_time", 0) or 0) - off),
             end_time=max(0.0, float(s.get("end_time", 0) or 0) - off))
        for s in segs
    ]

  total = media_dur(audio)
  if not math.isfinite(total) or total <= 0:
    raise RuntimeError("无法读取现有音轨时长，已停止对轴")
  starts = _align_lyrics(lyrics, segs, total) if segs else []
  durs = _shot_durations(shots, starts, total)
  print(f"  -> 音画对轴完成：共 {len(shots)} 镜，总长 {sum(durs):.2f}s")
  return audio, durs


def _write_subtitles(project: dict, shots: list, durations: list, out_dir: Path):
  title = project.get("title") or out_dir.parent.name
  lrc_lines, srt_lines = [f"[ti:{title}]", ""], []
  rows = ["镜号\t起\t止\t时长\t歌词"]
  t, idx = 0.0, 1
  for i, shot in enumerate(shots):
    dur = float(durations[i])
    text = (shot.get("narration") or "").strip()
    if text:
      srt_lines += [str(idx), f"{srt_time(t)} --> {srt_time(t + dur)}", text, ""]
      lrc_lines.append(f"{lrc_time(t)}{text}")
      idx += 1
    rows.append(f"{shot['shot_id']:03d}\t{t:.2f}\t{t + dur:.2f}\t{dur:.2f}\t{text or '（空镜）'}")
    t += dur
  (out_dir / "字幕.srt").write_text("\n".join(srt_lines), encoding="utf-8")
  (out_dir / "MV同步歌词.lrc").write_text("\n".join(lrc_lines) + "\n", encoding="utf-8")
  (out_dir / "分镜切点表.txt").write_text("\n".join(rows), encoding="utf-8")


def step4_compose(project: dict, shots: list, out_dir: Path, durations: list,
                  audio: Path, workflow_path: Path = H3_WF_PATH, *, soundtrack_snapshot=None):
  if not audio or not Path(audio).exists():
    raise RuntimeError("缺少可用音轨，无法合成 MV 成片")
  if any(not (out_dir / f"shot_{s['shot_id']:03d}.mp4").exists() for s in shots):
    raise RuntimeError("缺少部分镜头视频，无法合成 MV 成片")

  print(stage_banner(MV_STAGES, "字幕与成片合成", "逐段重编码 + 合成 MV 成片"))
  endpoints = project.get("mv_frame_mode") == "fl2va"
  if endpoints:
    if soundtrack_snapshot is None:
      raise RuntimeError("MV FL2VA 合成需要经过校验的已有音轨快照")
    soundtrack_snapshot.require_current(audio,FPS)
    total = soundtrack_snapshot.duration
    if abs(sum(durations)-total) > .5/FPS:
      raise RuntimeError("音轨总长与已审核镜长不一致，请重新规划与审核")
    validate_mv_slots(durations,FPS)
  else:
    total = media_dur(audio)
  frames_all = mv_mix_frames(durations, total, FPS)

  with temporary_work_dir(out_dir / "_compose") as tmp:
    target_size = delivery_size(
        project, "mv", workflow_path, target_resolution(workflow_path) or (864, 480)
    )
    options = {"preserve_endpoints": True} if project.get("mv_frame_mode") == "fl2va" else {}
    listfile = concat_video_segments(shots, frames_all, out_dir, tmp, target_size, **options)
    tmp_movie = tmp / "成片.mp4"
    mix_audio = soundtrack_snapshot.staged_copy(tmp,FPS) if endpoints else audio
    run_ffmpeg([
        "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(listfile), "-i", str(mix_audio),
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        "-shortest", str(tmp_movie),
    ], check=True)
    if endpoints:
      soundtrack_snapshot.require_current(audio,FPS)
    final = finalize_movie(tmp_movie, out_dir)
  if project.get("mv_frame_mode") != "fl2va":
    (out_dir / "_asr.wav").unlink(missing_ok=True)
  print(f"  -> MV 成片已合成: {final.name}（{media_dur(final):.2f}s / {sum(frames_all)} 帧）")
  _write_subtitles(project, shots, durations, out_dir)


def _legacy_main():
  # MV accepts only an optional project path. Never silently ignore a typo or
  # a command intended for the comic tool and launch production instead.
  if len(sys.argv) > 2 or (len(sys.argv) == 2 and sys.argv[1].startswith("-")):
    print("[运行中断] 用法：python -m ai_studio.cli.run_mv [项目]")
    sys.exit(1)

  from ai_studio.core.review.quality import QualityPending, enabled as quality_enabled, validate_quality_project, ensure_storyboard_review
  logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
  state, exit_code = {}, 0
  try:
    work_dir = resolve_target_dir(sys.argv, MV_ROOT, r"projects\mv\歌曲名\project.json")
    project_path = work_dir / "project.json"
    project = load_json_tolerant(project_path)
    validate_quality_project(project, work_dir)
    backend, video_mode = select_mv_backend(project, CFG)
    endpoints = video_mode == "fl2va"
    video_wf_path = {"pika_ref2va": H3_PIKA_WF_PATH, "i2va": H3_WF_PATH, "fl2va": H3_FL2VA_WF_PATH}[video_mode]
    validate_project(project, str(project_path), video_mode=video_mode, production_kind="mv")
    track = mv_soundtrack(project, work_dir) if endpoints else None
    video_options = {"preflighted_workflow": prepare_mv_graph(video_wf_path),
                     "mv_frame_proofs": {}} if endpoints else {}
    if endpoints:
      from ai_studio.core.comfy.runner.mv_visual_output import require_ffprobe
      require_ffprobe()
    keyframes_dir, out_dir = work_dir / "keyframes", work_dir / "output"
    keyframes_dir.mkdir(exist_ok=True)
    out_dir.mkdir(exist_ok=True)

    print(
        f">>> 启动【横屏音乐 MV 生产线】 | 视频后端: {backend} | "
        f"工程目录: {work_dir.relative_to(BASE_DIR) if work_dir.is_relative_to(BASE_DIR) else work_dir}"
    )

    def ordered_shots(validated):
      return sorted(validated.get("shots", []), key=lambda s: s.get("shot_id", 0))

    def song(validated, state):
      if not step1_generate_song(validated.get("music", {}), out_dir):
        raise RuntimeError("歌曲生成失败：未捕获到有效音频输出")

    def qc_song(validated, state):
      step1c_qc_song(validated.get("music", {}), out_dir)

    def prepare(validated, state):
      if endpoints:
        shots = ordered_shots(validated)
        state["audio"] = track
        frozen = freeze_mv_soundtrack(track,FPS) if track else None
        state["mv_track"] = frozen
        video_options["mv_soundtrack_signature"] = frozen.sha256 if frozen else ""
        state["durations"] = (_shot_durations(shots, [], frozen.duration) if frozen else
                              [float(s.get("duration", 4)) for s in shots])
        validate_mv_slots(state["durations"], FPS)
      else:
        state["audio"], state["durations"] = step1b_prepare(validated, out_dir)
      if len(state["durations"]) != len(ordered_shots(validated)) or any(
          d <= 0 for d in state["durations"]):
        raise ValueError("音画对轴时长无效，请检查歌词与镜头数量")
      (out_dir / "镜头时长.json").write_text(
          json.dumps(state["durations"], ensure_ascii=False, indent=2), encoding="utf-8")

    def frames(validated, state):
      result = render_keyframes(T2I_WF_PATH, validated, ordered_shots(validated), keyframes_dir, mode="mv")
      state.setdefault("status", {}).update({f"首帧_{sid}": v for sid, v in result.items()})

    def tails(validated, state):
      shots = ordered_shots(validated)
      if not quality_enabled(validated) and validated.get("review", {}).get("enabled", True):
        from ai_studio.core.review.mv import check_review
        check_review(shots, keyframes_dir, out_dir / "review", "images")
      result = render_tailframes(T2I_WF_PATH, validated, shots, keyframes_dir, mode="mv")
      state.setdefault("status", {}).update({f"尾帧_{sid}": v for sid, v in result.items()})

    def videos(validated, state):
      if endpoints and state.get("mv_track"):
        state["mv_track"].require_current(state["audio"],FPS)
      ensure_storyboard_review(validated, work_dir, state["durations"])
      relations = pika_mv_audio_relations(ordered_shots(validated), state["durations"], FPS) if video_mode == "pika_ref2va" else {}
      if not quality_enabled(validated) and validated.get("review", {}).get("enabled", True):
        from ai_studio.core.review.mv import check_review
        shots = ordered_shots(validated)
        check_review(shots, keyframes_dir, out_dir / "review", "images")
        if endpoints:
          check_review(shots, keyframes_dir, out_dir / "review", "tails")
          from ai_studio.core.comfy.runner.mv_frame_inputs import capture_mv_frames
          for shot in shots:
            sid=shot["shot_id"]
            video_options["mv_frame_proofs"][sid]=capture_mv_frames(
                validated,shot,keyframes_dir/f"{sid:03d}.png",keyframes_dir/f"{sid:03d}_end.png",out_dir/"review")
        offset = 0.0
        for shot, duration in zip(shots, state["durations"]):
          result = render_h3_videos(
              video_wf_path, [shot], keyframes_dir, out_dir, [duration],
              label="MV 视频", project=validated,
              video_mode=video_mode, reference_audio_path=(
                  state["audio"] if video_mode == "pika_ref2va" else None),
              reference_audio_offset=offset, reference_audio_relation=relations, **video_options,
          )
          if result.get(shot["shot_id"]) not in ("success", "skipped"):
            raise RuntimeError(f"第 {shot['shot_id']} 镜渲染失败")
          check_review([shot], out_dir, out_dir / "review", "videos")
          offset += float(duration)
        state.setdefault("status", {}).update({f"视频_{s['shot_id']}": "success" for s in shots})
        return
      result = render_h3_videos(
          video_wf_path, ordered_shots(validated), keyframes_dir, out_dir,
          state["durations"], label="MV 视频", project=validated,
          video_mode=video_mode,
          reference_audio_path=(state["audio"] if video_mode == "pika_ref2va" else None),
          reference_audio_relation=relations, **video_options,
      )
      state.setdefault("status", {}).update({f"视频_{sid}": v for sid, v in result.items()})

    def finish(validated, state):
      if endpoints:
        video_options["preflighted_workflow"].require_current(video_wf_path)
        for proof in video_options["mv_frame_proofs"].values():
          proof.require_current()
      shots = ordered_shots(validated)
      if validated.get("compose", True):
        step4_compose(
            validated, shots, out_dir, state["durations"], state["audio"],
            workflow_path=video_wf_path,
            **({"soundtrack_snapshot":state["mv_track"]} if endpoints else {}),
        )
      else:
        _write_subtitles(validated, shots, state["durations"], out_dir)

    callbacks = {
        "生成完整歌曲": song,
        "歌曲收尾质检": qc_song,
        "音轨精修与音画对轴": prepare,
        "绘制首帧": frames,
        "渲染 H3 视频": videos,
        "字幕与成片合成": finish,
    }
    stages = MV_STAGES
    if endpoints:
      callbacks["绘制尾帧"] = tails
      stages = (*MV_STAGES[2:4], "绘制尾帧", *MV_STAGES[4:])
    run_pipeline(
        project,
        [(name, callbacks[name]) for name in stages],
        str(project_path), state=state, video_mode=video_mode, production_kind="mv",
    )
    print_status_summary(state)
    if has_failures(state):
      exit_code = 1
      print("\n[完成但有失败] 请查看上方逐镜状态后重跑失败镜头。")
    else:
      print(f"\n音乐 MV 全自动生产完成！输出位于: {out_dir}")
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
