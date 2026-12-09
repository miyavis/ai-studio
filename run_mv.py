import difflib
import json
import logging
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from core.comfy_client import BASE_DIR, FPS, load_json_tolerant, resolve_target_dir
from core.pipeline import has_failures, print_status_summary, run_pipeline, temporary_work_dir
from core.project import validate_project
from core.media_utils import (
    archive_existing_movie,
    concat_video_segments,
    lrc_time,
    run_ffmpeg,
    media_dur,
    srt_time,
    tail_silence,
)
from core.workflow_runner import render_h3_videos, render_keyframes, run_acestep

ACESTEP_WF_PATH = BASE_DIR / "workflows" / "acestep_api.json"
T2I_WF_PATH = BASE_DIR / "workflows" / "t2i_mv_api.json"
H3_WF_PATH = BASE_DIR / "workflows" / "h3_api_mv.json"
MV_ROOT = BASE_DIR / "projects" / "mv"

_VOCAL_CONFLICT_RE = re.compile(
    r",?\s*\b(no vocals|instrumental only|instrumental|solo piano intro)\b",
    re.IGNORECASE,
)
_BPM_TAG_RE = re.compile(r",?\s*\b\d{2,3}\s*bpm\b", re.IGNORECASE)
_KEY_TAG_RE = re.compile(r",?\s*\b[A-G][#b]?\s*(?:major|minor)\b", re.IGNORECASE)
TAG_KEYWORD_LIMIT = 12
# Official ACE-Step treats parentheses in lyrics as backing vocals, not as
# instrumental instructions. Drop standalone instruction lines supplied by users.
_PARENTHETICAL_INSTRUCTION_RE = re.compile(
    r"^\s*\((instrumental[^)]*|inst|no vocals[^)]*)\)\s*$", re.IGNORECASE
)

def _strip_tag(tags: str, pattern: re.Pattern, reason: str) -> str:
  purged = pattern.sub("", tags).strip(", ")
  if purged != tags:
    print(f"  [参数净化] {reason}")
  return purged

def _clean_lyrics(lyrics: str) -> str:
  """Remove standalone parenthetical instrumental instructions from user lyrics."""
  lines = [line for line in lyrics.splitlines() if not _PARENTHETICAL_INSTRUCTION_RE.match(line)]
  return "\n".join(lines)


def _sanitize_music_tags(tags: str, has_lyrics: bool, bpm: int = 0, keyscale: str = "") -> str:
  clean = tags.strip()
  if has_lyrics and clean:
    clean = _strip_tag(
        clean, _VOCAL_CONFLICT_RE, "已自动剔除与人声演唱冲突的 no vocals / instrumental 标签"
    )
  if clean and bpm:
    clean = _strip_tag(clean, _BPM_TAG_RE, "速度已由 bpm 参数控制，已剔除 tags 中的 BPM 描述")
  if clean and keyscale:
    clean = _strip_tag(clean, _KEY_TAG_RE, "调性已由 keyscale 参数控制，已剔除 tags 中的调性描述")
  count = len([t for t in clean.split(",") if t.strip()])
  if count > TAG_KEYWORD_LIMIT:
    print(f"  [提示] tags 共 {count} 项，超出官方建议的 5–12 个关键词，风格可能被稀释")
  return clean

def _estimate_song_duration(
    lyrics: str, req_duration: float, intro_target: float, outro_target: float
) -> float:
  clean_lines = [
      l.strip() for l in lyrics.splitlines()
      if l.strip() and not l.strip().startswith("[") and not l.strip().startswith("(")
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

def step1_generate_song(music_cfg: dict, out_dir: Path):
  lyrics = music_cfg.get("lyrics", "")
  bpm = int(music_cfg.get("bpm") or 0)
  keyscale = music_cfg.get("keyscale", "")
  tags = _sanitize_music_tags(music_cfg.get("tags", ""), bool(lyrics.strip()), bpm, keyscale)
  duration = _estimate_song_duration(
      lyrics,
      float(music_cfg.get("duration", 150)),
      float(music_cfg.get("intro_target", 8.0)),
      float(music_cfg.get("outro_target", 7.0)),
  )

  if lyrics:
    (out_dir / "完整歌词.txt").write_text(
        f"【曲风标签】\n{tags}\n\n【完整歌词】\n{lyrics}\n", encoding="utf-8"
    )

  if [p for p in sorted(out_dir.glob("song.*")) if not p.stem.endswith("_clean")]:
    print(">>> 检测到已存在歌曲文件 song.*，跳过重复生成。")
    return True

  print("\n================ [阶段 1/4] 一次性原生编曲生成完整歌曲 ================")
  norm_lyrics = _clean_lyrics(lyrics.strip())
  if norm_lyrics:
    # 空结构标记即器乐段；官方把歌词里的括号当背景和声，故不注入且会剔除独立的器乐说明行。
    if "[intro]" not in norm_lyrics.lower():
      norm_lyrics = "[Intro]\n\n" + norm_lyrics
    if "[outro]" not in norm_lyrics.lower():
      norm_lyrics += "\n\n[Outro]"

  tail = music_cfg.get("tags_extra", "clean ending, tight arrangement")
  full_tags = f"{tags}, {tail}" if tail else tags
  ok = run_acestep(
      ACESTEP_WF_PATH,
      full_tags,
      norm_lyrics,
      duration,
      out_dir / "song.flac",
      bpm=bpm,
      keyscale=keyscale,
      use_lm=True,
  )
  if not ok:
    print("  [警告] 未捕获到音频输出，请检查 acestep_api.json 节点配置。")
  return bool(ok)

def step1c_qc_song(music_cfg: dict, out_dir: Path, max_retry: int = 2):
  songs = [p for p in sorted(out_dir.glob("song.*")) if not p.stem.endswith("_clean")]
  if not songs:
    return
  song = songs[0]
  for attempt in range(max_retry + 1):
    tail = tail_silence(song)
    if tail <= 3.0:
      print(f"  -> 歌曲收尾检查通过（尾部静音 {tail:.2f}s）")
      return
    if attempt == max_retry:
      print(f"  [警告] 歌曲尾部静音仍有 {tail:.2f}s，保留当前版本")
      return
    print(f"  [提示] 尾部静音 {tail:.2f}s，重新生成（第 {attempt + 1} 次重试）")
    song.unlink(missing_ok=True)
    for old in out_dir.glob("song_clean*"):
      old.unlink(missing_ok=True)
    step1_generate_song(music_cfg, out_dir)
    songs = [p for p in sorted(out_dir.glob("song.*")) if not p.stem.endswith("_clean")]
    if not songs:
      return
    song = songs[0]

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

  clean_dur = max(5.0, trim_end - trim_start)
  cleaned = out_dir / f"{audio.stem}_clean.flac"
  af = []
  if trim_start > 0.5:
    af.append("afade=t=in:st=0:d=1.5")
  af.append(f"afade=t=out:st={max(0.0, clean_dur - 2.5):.3f}:d=2.5")

  run_ffmpeg(
      [
          "-y", "-hide_banner", "-loglevel", "error",
          "-ss", f"{trim_start:.3f}", "-i", str(audio), "-t", f"{clean_dur:.3f}",
          "-af", ",".join(af), "-c:a", "flac", str(cleaned),
      ],
      check=True,
  )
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

def step1b_prepare(project: dict, out_dir: Path):
  music_cfg = project.get("music", {})
  shots = sorted(project.get("shots", []), key=lambda s: s.get("shot_id", 0))
  songs = [p for p in sorted(out_dir.glob("song.*")) if not p.stem.endswith("_clean")]
  if not songs:
    return None, [float(s.get("duration", 4)) for s in shots]

  lyrics = [
      l.strip() for l in (music_cfg.get("lyrics") or "").splitlines()
      if l.strip() and not l.strip().startswith("[") and not l.strip().startswith("(")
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

  total = media_dur(audio) or float(music_cfg.get("duration") or 150)
  starts = _align_lyrics(lyrics, segs, total) if segs else []
  if not starts:
    durs = [float(s.get("duration", 4)) for s in shots]
    scale = total / max(0.1, sum(durs))
    return audio, [d * scale for d in durs]

  n_intro = 0
  for s in shots[:-1]:
    if str(s.get("narration") or "").strip():
      break
    n_intro += 1
  n_intro = max(1, min(n_intro, len(shots) - 1))

  w = [max(0.5, float(shots[i].get("duration") or 1.0)) for i in range(n_intro)]
  durs = [starts[0] * x / sum(w) for x in w]
  durs += [max(0.3, starts[i] - starts[i - 1]) for i in range(1, len(starts))]
  tail_n = 0
  for s in reversed(shots):
    if str(s.get("narration") or "").strip():
      break
    tail_n += 1
  tail_n = min(len(shots), tail_n + 1)
  tw = [max(0.5, float(shots[len(shots) - tail_n + k].get("duration") or 1.0)) for k in range(tail_n)]
  durs.extend(max(0.8, total - sum(durs)) * x / sum(tw) for x in tw)
  durs[-1] = round(durs[-1] + (total - sum(durs)), 3)
  durs = (durs + [total / max(1, len(shots))] * len(shots))[:len(shots)]
  print(f"  -> 音画对轴完成：原生前奏 {starts[0]:.2f}s，共 {len(shots)} 镜，总长 {sum(durs):.2f}s")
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

def step4_compose(project: dict, shots: list, out_dir: Path, durations: list, audio: Path):
  if not audio or not Path(audio).exists():
    raise RuntimeError("缺少可用音轨，无法合成 MV 成片")
  if any(not (out_dir / f"shot_{s['shot_id']:03d}.mp4").exists() for s in shots):
    raise RuntimeError("缺少部分镜头视频，无法合成 MV 成片")

  print("\n================ [阶段 4/4] 逐段重编码 + 合成 MV 成片 ================")
  total = media_dur(audio)
  frames_all = [max(1, int(round(float(durations[i]) * FPS))) for i in range(len(shots))]
  gap = max(1, int(round(total * FPS))) - sum(frames_all)
  if gap:
    frames_all[-1] = max(1, frames_all[-1] + gap)

  dst = archive_existing_movie(out_dir)
  with temporary_work_dir(out_dir / "_compose") as tmp:
    listfile = concat_video_segments(shots, frames_all, out_dir, tmp, "864:480")
    run_ffmpeg([
        "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(listfile), "-i", str(audio),
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        "-shortest", str(dst),
    ], check=True)
  (out_dir / "_asr.wav").unlink(missing_ok=True)
  print(f"  -> MV 成片已合成: {dst.name}（{media_dur(dst):.2f}s / {sum(frames_all)} 帧）")
  _write_subtitles(project, shots, durations, out_dir)

def main():
  logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
  state, exit_code = {}, 0
  try:
    work_dir = resolve_target_dir(sys.argv, MV_ROOT, r"projects\mv\歌曲名\project.json")
    project_path = work_dir / "project.json"
    project = load_json_tolerant(project_path)
    validate_project(project, str(project_path))
    keyframes_dir, out_dir = work_dir / "keyframes", work_dir / "output"
    keyframes_dir.mkdir(exist_ok=True)
    out_dir.mkdir(exist_ok=True)

    print(f">>> 启动【横屏音乐 MV 生产线】 | 工程目录: {work_dir.relative_to(BASE_DIR)}")

    def ordered_shots(validated):
      return sorted(validated.get("shots", []), key=lambda s: s.get("shot_id", 0))

    def song(validated, state):
      if not step1_generate_song(validated.get("music", {}), out_dir):
        raise RuntimeError("歌曲生成失败：未捕获到有效音频输出")

    def qc_song(validated, state):
      step1c_qc_song(validated.get("music", {}), out_dir)

    def prepare(validated, state):
      state["audio"], state["durations"] = step1b_prepare(validated, out_dir)

    def frames(validated, state):
      result = render_keyframes(T2I_WF_PATH, validated, ordered_shots(validated), keyframes_dir, mode="mv")
      state.setdefault("status", {}).update({f"首帧_{sid}": v for sid, v in result.items()})

    def videos(validated, state):
      result = render_h3_videos(
          H3_WF_PATH, ordered_shots(validated), keyframes_dir, out_dir,
          state["durations"], label="MV 视频",
      )
      state.setdefault("status", {}).update({f"视频_{sid}": v for sid, v in result.items()})

    def finish(validated, state):
      shots = ordered_shots(validated)
      if validated.get("compose", True):
        step4_compose(validated, shots, out_dir, state["durations"], state["audio"])
      else:
        _write_subtitles(validated, shots, state["durations"], out_dir)

    run_pipeline(project, [
        ("生成完整歌曲", song),
        ("歌曲收尾质检", qc_song),
        ("音轨精修与音画对轴", prepare),
        ("绘制首帧", frames),
        ("渲染 H3 视频", videos),
        ("字幕与成片合成", finish),
    ], str(project_path), state=state)
    print_status_summary(state)
    if has_failures(state):
      exit_code = 1
      print("\n[完成但有失败] 请查看上方逐镜状态后重跑失败镜头。")
    else:
      print(f"\n音乐 MV 全自动生产完成！输出位于: {out_dir}")
  except Exception as e:
    exit_code = 1
    print(f"\n[运行中断] {e}")
    print_status_summary(state)
  finally:
    if sys.stdin and sys.stdin.isatty():
      input("\n按回车键退出...")
  if exit_code:
    sys.exit(exit_code)

if __name__ == "__main__":
  main()
