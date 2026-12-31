import functools
import json
import os
import re
import shutil
import subprocess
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


def srt_time(seconds: float) -> str:
  ms = int(round(seconds * 1000))
  h, ms = divmod(ms, 3600000)
  m, ms = divmod(ms, 60000)
  s, ms = divmod(ms, 1000)
  return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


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
