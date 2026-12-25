"""Content-addressed review gates for MV images and rendered clips."""
import hashlib
import json
import subprocess
from pathlib import Path

from ai_studio.core.media.utils import ffmpeg_bin, media_dur


def digest(path):
  h = hashlib.sha256()
  with Path(path).open("rb") as f:
    for chunk in iter(lambda: f.read(1024 * 1024), b""):
      h.update(chunk)
  return h.hexdigest()


def review_items(shots, directory, kind):
  directory = Path(directory)
  pattern = {"images": "{:03d}.png", "tails": "{:03d}_end.png", "videos": "shot_{:03d}.mp4"}[kind]
  return {str(s["shot_id"]): directory / pattern.format(s["shot_id"]) for s in shots}


def check_review(shots, directory, review_dir, kind):
  """Reject missing files and approvals whose content has changed."""
  review_dir = Path(review_dir) / kind
  review_dir.mkdir(parents=True, exist_ok=True)
  items = review_items(shots, directory, kind)
  missing, pending = [], []
  for sid, path in items.items():
    if not path.is_file() or path.stat().st_size == 0:
      missing.append(sid)
      continue
    approval = review_dir / f"{int(sid):03d}.ok"
    if not approval.is_file() or approval.read_text(encoding="ascii").strip() != digest(path):
      pending.append(sid)
  if missing or pending:
    raise RuntimeError(
        f"MV {kind} 质检未完成，缺失镜头 {missing}，待检查镜头 {pending}。"
        "请用 python -m ai_studio.cli.review_mv 查看并批准当前版本后重新启动。"
    )


def approve(shots, directory, review_dir, kind, ids):
  items = review_items(shots, directory, kind)
  folder = Path(review_dir) / kind
  folder.mkdir(parents=True, exist_ok=True)
  for sid in ids:
    path = items[str(sid)]
    (folder / f"{int(sid):03d}.ok").write_text(digest(path), encoding="ascii")


def video_preview(video, destination, duration):
  from PIL import Image
  usable = min(float(duration), media_dur(video))
  if usable <= 0:
    raise ValueError(f"视频时长无效 {video}")
  frames = []
  for fraction in (0.02, 0.33, 0.66, 0.95):
    result = subprocess.run(
        [ffmpeg_bin(), "-loglevel", "error", "-ss", str(usable * fraction),
         "-i", str(video), "-frames:v", "1", "-vf", "scale=400:224",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True,
    )
    frames.append(Image.frombytes("RGB", (400, 224), result.stdout))
  sheet = Image.new("RGB", (1600, 224))
  for i, frame in enumerate(frames):
    sheet.paste(frame, (i * 400, 0))
  Path(destination).parent.mkdir(parents=True, exist_ok=True)
  sheet.save(destination, quality=92)
