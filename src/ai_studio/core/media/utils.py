import functools
import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Iterable, Optional

from ai_studio.core.comfy.client import CFG, FPS


def ffmpeg_bin() -> str:
  """Return the bundled FFmpeg binary when available, otherwise PATH FFmpeg."""
  try:
    import imageio_ffmpeg
    binary = imageio_ffmpeg.get_ffmpeg_exe()
    if binary and Path(binary).is_file():
      return binary
  except Exception:
    pass
  return shutil.which("ffmpeg") or ""


def ffprobe_bin() -> str:
  """Locate ffprobe; imageio-ffmpeg bundles ffmpeg but not necessarily ffprobe."""
  return shutil.which("ffprobe") or ""


def configured_media_binary(name: str, fallback) -> str:
  """An explicit machine-level executable path, never a project-controlled command."""
  configured = os.environ.get(name)
  if configured is None:
    return fallback()
  path = Path(configured)
  if not configured or not path.is_absolute() or not path.is_file():
    raise FileNotFoundError(f"{name} must point to an existing absolute executable path")
  return str(path.resolve(strict=True))


def encoding_ffmpeg_bin() -> str:
  return configured_media_binary("AI_STUDIO_ENCODE_FFMPEG", ffmpeg_bin)


def run_ffmpeg(
    args: Iterable[str],
    *,
    timeout: Optional[float] = None,
    check: bool = True,
    capture_output: bool = True,
    binary: Optional[str] = None,
) -> subprocess.CompletedProcess:
  """Run FFmpeg consistently, with availability checks and useful errors.

  `args` are arguments after the executable. Commands use argv (never a shell),
  so paths and user-provided filenames are not interpreted by a shell.
  """
  binary = ffmpeg_bin() if binary is None else binary
  if not binary:
    raise FileNotFoundError(
        "未找到 FFmpeg。请安装 FFmpeg 并加入 PATH，或安装 imageio-ffmpeg。"
    )
  command = [binary, *[str(arg) for arg in args]]
  try:
    result = subprocess.run(
        command,
        capture_output=capture_output,
        text=capture_output,
        errors="replace" if capture_output else None,
        timeout=timeout,
        check=False,
    )
  except subprocess.TimeoutExpired as exc:
    raise TimeoutError(f"FFmpeg 执行超时（{timeout}s）：{' '.join(command[:5])}...") from exc
  if check and result.returncode:
    detail = (result.stderr or "").strip()
    if len(detail) > 2000:
      detail = detail[-2000:]
    raise subprocess.CalledProcessError(
        result.returncode, command, output=result.stdout, stderr=detail
    )
  return result


def _duration_from_ffprobe(path: Path) -> float:
  probe = ffprobe_bin()
  if not probe:
    return 0.0
  try:
    result = subprocess.run(
        [probe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=20,
        check=False,
    )
    if result.returncode:
      return 0.0
    duration = float(json.loads(result.stdout).get("format", {}).get("duration", 0))
    return duration if duration > 0 else 0.0
  except (OSError, ValueError, TypeError, json.JSONDecodeError, subprocess.TimeoutExpired):
    return 0.0


@functools.lru_cache(maxsize=512)
def _cached_media_dur(path: str, mtime_ns: int, size: int, ffmpeg_path: str) -> float:
  """Cache by file identity/version so changed media automatically invalidates."""
  del mtime_ns, size  # included in the key to invalidate stale entries
  p = Path(path)
  duration = _duration_from_ffprobe(p)
  if duration > 0:
    return duration
  if not ffmpeg_path:
    return 0.0
  # FFmpeg prints input metadata to stderr and normally exits non-zero without output.
  result = run_ffmpeg(["-hide_banner", "-i", str(p)], timeout=20, check=False)
  match = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", result.stderr or "")
  if not match:
    return 0.0
  hours, minutes, seconds = match.groups()
  return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def media_dur(p: Path) -> float:
  path = Path(p)
  if not path.is_file():
    return 0.0
  try:
    stat = path.stat()
  except OSError:
    return 0.0
  return _cached_media_dur(
      str(path.resolve()), stat.st_mtime_ns, stat.st_size, ffmpeg_bin()
  )


def clear_media_cache() -> None:
  """Clear cached duration probes (useful after external media replacement)."""
  _cached_media_dur.cache_clear()


def tail_silence(p: Path, noise_db: float = -35.0) -> float:
  path = Path(p)
  if not path.is_file():
    raise FileNotFoundError(f"缺少待检查的音轨：{path}")
  total = media_dur(path)
  if not math.isfinite(total) or total <= 0:
    raise RuntimeError(f"无法确认音轨时长：{path.name}")
  result = run_ffmpeg(
      ["-hide_banner", "-i", str(path), "-map", "0:a:0", "-af",
       f"silencedetect=n={noise_db}dB:d=1.0", "-f", "null", "-"],
      timeout=max(60, int(total * 2)), check=True,
  )
  log = (result.stderr or "") + (result.stdout or "")
  events = re.findall(r"\bsilence_(start|end):\s*([-+\d.eE]+)", log)
  # FFmpeg commonly emits silence_end at EOF, even for a silent tail.
  # A quiet interval which ended before the track's end is not a silent tail.
  if events and events[-1][0] == "start":
    return max(0.0, total - float(events[-1][1]))
  if (len(events) >= 2 and events[-2][0] == "start"
      and abs(float(events[-1][1]) - total) <= 0.025):
    return max(0.0, total - float(events[-2][1]))
  return 0.0


def srt_time(seconds: float) -> str:
  ms = int(round(seconds * 1000))
  h, ms = divmod(ms, 3600000)
  m, ms = divmod(ms, 60000)
  s, ms = divmod(ms, 1000)
  return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def lrc_time(seconds: float) -> str:
  mins = int(seconds // 60)
  secs = seconds % 60
  return f"[{mins:02d}:{secs:05.2f}]"


def parse_target_size(value) -> tuple[int, int]:
  """Accept ``"W:H"``, ``(W, H)`` or ``{"width": W, "height": H}``."""
  if isinstance(value, (tuple, list)) and len(value) == 2:
    w, h = int(value[0]), int(value[1])
  elif isinstance(value, dict):
    w, h = int(value["width"]), int(value["height"])
  elif isinstance(value, str) and re.fullmatch(r"\s*\d+\s*:\s*\d+\s*", value):
    w, h = (int(v.strip()) for v in value.split(":"))
  else:
    raise ValueError(f"无法识别的目标尺寸：{value!r}")
  if w <= 0 or h <= 0:
    raise ValueError(f"目标尺寸必须为正数：{value!r}")
  return w, h


def delivery_size(project: dict, mode: str, wf_path: Path, fallback) -> tuple[int, int]:
  """Final output size: project override > config.json > render workflow.

  Important when latent_upscale refine is enabled: the rendered shots are larger
  than the H3 workflow canvas, so the compose target must not silently shrink
  them back to the base resolution.
  """
  raw = (project or {}).get("delivery_size")
  source = "project.json"
  if raw is None:
    raw = (CFG.get("delivery_size") or {}).get(mode)
    source = "config.json"
  if raw is None:
    raw = fallback
    source = "H3 工作流"
  size = parse_target_size(raw)
  print(f"  -> 交付尺寸 {size[0]}x{size[1]}（来源：{source}）")
  return size


def concat_video_segments(
    shots: list,
    frames_all: list,
    out_dir: Path,
    tmp_dir: Path,
    scale_wh,
    *, preserve_endpoints=False,
) -> Path:
  if not ffmpeg_bin():
    raise FileNotFoundError("未找到 FFmpeg，无法拼接视频段。")
  width, height = parse_target_size(scale_wh)
  scale_filter = (
      f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
      f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
  )
  tmp_dir.mkdir(parents=True, exist_ok=True)
  listfile = tmp_dir / "list.txt"
  lines = []
  for i, shot in enumerate(shots):
    src = out_dir / f"shot_{shot['shot_id']:03d}.mp4"
    if not src.is_file():
      raise FileNotFoundError(f"缺少视频片段：{src}")
    frames = frames_all[i]
    native = media_dur(src) or (frames / FPS)
    needed = frames / FPS
    # H3 always renders at least the requested frames (the Director node rounds
    # up to its 17k+5 grid), so retiming would speed the motion up. Cut the tail
    # instead; only freeze-pad when the source really is shorter than the slot.
    pre = ""
    if preserve_endpoints and frames < 2:
      raise ValueError("MV FL2VA 时槽至少要容纳首、尾两帧")
    if preserve_endpoints and native > needed + 1e-3:
      # New MV graphs produce a fixed FPS clip. Pick exactly K of N frames,
      # including indices 0 and N-1; trimming an overlong H3 clip loses its endpoint.
      n = max(frames, round(native * FPS))
      last, out_last = n - 1, frames - 1
      pre = (f"select='eq(n,round(round(n*{out_last}/{last})*{last}/{out_last}))',"
             f"setpts=N/({FPS}*TB),")
    elif native + 1e-3 < needed:
      pre = f"tpad=stop_mode=clone:stop_duration={needed - native:.6f},"
      print(f"  [提示] {src.name} 实际 {native:.2f}s 短于所需 {needed:.2f}s，已定格末帧补齐。")
    dst = tmp_dir / f"c{i:03d}.mp4"
    run_ffmpeg(
        [
            "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
            "-an", "-vf",
            f"{pre}fps={FPS},{scale_filter},setsar=1,format=yuv420p",
            "-frames:v", str(frames), "-c:v", "libx264", "-crf", "19",
            "-preset", "veryfast", "-r", str(FPS), str(dst),
        ],
        timeout=max(300, int(native * 20)),
    )
    # Escape apostrophes using FFmpeg concat-demuxer syntax.
    escaped = dst.resolve().as_posix().replace("'", "'\\''")
    lines.append(f"file '{escaped}'")
  listfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
  return listfile


def _archive_current(dst: Path):
  if not dst.exists():
    return None
  stamp = time.strftime("%H%M%S")
  target = dst.with_name(f"成片_旧版_{stamp}.mp4")
  counter = 1
  while target.exists():
    target = dst.with_name(f"成片_旧版_{stamp}_{counter}.mp4")
    counter += 1
  dst.rename(target)
  print(f"  -> 旧成片已归档为 {target.name}")
  return target


def finalize_movie(tmp_path: Path, out_dir: Path) -> Path:
  """Publish a finished render without leaving a gap in 成片.mp4.

  The old cut is moved aside first, and if publishing the new file fails it is
  moved back, so a failed compose never destroys the current deliverable.
  """
  dst = out_dir / "成片.mp4"
  archived = _archive_current(dst)
  try:
    os.replace(tmp_path, dst)
  except Exception:
    if archived is not None and not dst.exists():
      archived.rename(dst)
      print("  [提示] 发布失败，旧成片已恢复")
    raise
  return dst
