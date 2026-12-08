import re
import shutil
import subprocess
import time
from pathlib import Path
from .comfy_client import FPS

def ffmpeg_bin() -> str:
  try:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()
  except Exception:
    return shutil.which("ffmpeg") or ""

def media_dur(p: Path) -> float:
  ff = ffmpeg_bin()
  if not ff or not Path(p).exists():
    return 0.0
  r = subprocess.run([ff, "-i", str(p)], capture_output=True, text=True, errors="ignore")
  m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr or "")
  if not m:
    return 0.0
  h, mi, s = m.groups()
  return int(h) * 3600 + int(mi) * 60 + float(s)

def tail_silence(p: Path, noise_db: float = -35.0) -> float:
  ff = ffmpeg_bin()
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
  total = media_dur(p)
  if starts and len(starts) > len(ends):
    return max(0.0, total - float(starts[-1]))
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

def concat_video_segments(
    shots: list,
    frames_all: list,
    out_dir: Path,
    tmp_dir: Path,
    scale_wh: str,
) -> Path:
  ff = ffmpeg_bin()
  listfile = tmp_dir / "list.txt"
  lines = []
  for i, s in enumerate(shots):
    src = out_dir / f"shot_{s['shot_id']:03d}.mp4"
    frames = frames_all[i]
    native = media_dur(src) or (frames / FPS)
    factor = (frames / FPS) / native
    dst = tmp_dir / f"c{i:03d}.mp4"
    subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
            "-an", "-vf",
            f"setpts=PTS*{factor:.8f},fps={FPS},scale={scale_wh},setsar=1,format=yuv420p",
            "-frames:v", str(frames),
            "-c:v", "libx264", "-crf", "19", "-preset", "veryfast",
            "-r", str(FPS), str(dst),
        ],
        check=True,
    )
    lines.append(f"file '{dst.as_posix()}'")
  listfile.write_text("\n".join(lines), encoding="utf-8")
  return listfile

def archive_existing_movie(out_dir: Path) -> Path:
  dst = out_dir / "成片.mp4"
  if dst.exists():
    stamp = time.strftime("%H%M%S")
    dst.rename(out_dir / f"成片_旧版_{stamp}.mp4")
    print(f"  -> 旧成片已归档为 成片_旧版_{stamp}.mp4")
  return dst
