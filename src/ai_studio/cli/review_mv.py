"""Inspect and approve the current MV assets before continuing production."""
import argparse
from pathlib import Path

from ai_studio.core.review.mv import approve, review_items, video_preview
from ai_studio.core.comfy.client import load_json_tolerant


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("project", type=Path, help="目录或 project.json")
  parser.add_argument("kind", choices=("images", "tails", "videos"))
  parser.add_argument("--approve", nargs="+", type=int, default=[],
                      help="检查后批准指定镜头编号")
  parser.add_argument("--preview", nargs="+", type=int, default=[],
                      help="导出指定镜头预览")
  args = parser.parse_args()
  root = args.project if args.project.is_dir() else args.project.parent
  project = load_json_tolerant(root / "project.json")
  shots = project["shots"]
  out = root / "output"
  directory = root / "keyframes" if args.kind in ("images", "tails") else out
  items = review_items(shots, directory, args.kind)
  durations = {}
  if args.kind == "videos" and args.preview:
    import json
    timing = out / "镜头时长.json"
    if timing.is_file():
      values = json.loads(timing.read_text(encoding="utf-8"))
      durations = {str(s["shot_id"]): d for s, d in zip(
          sorted(shots, key=lambda s: s["shot_id"]), values)}
  by_id = {str(s["shot_id"]): s for s in shots}
  for sid in args.preview:
    path = items[str(sid)]
    if args.kind == "videos":
      dst = out / "review" / "previews" / f"{sid:03d}.jpg"
      video_preview(path, dst, durations.get(str(sid), by_id[str(sid)].get("duration", 4)))
      print(dst)
    else:
      print(path)
  if args.approve:
    approve(shots, directory, out / "review", args.kind, args.approve)
    print("已批准", args.approve)
  if not args.preview and not args.approve:
    for sid, path in items.items():
      from ai_studio.core.review.mv import digest
      marker = out / "review" / args.kind / f"{int(sid):03d}.ok"
      status = "缺失" if not path.is_file() else (
          "通过" if marker.is_file() and marker.read_text(encoding="ascii").strip() == digest(path)
          else "待检查")
      print(f"{int(sid):03d} {status} {path}")


if __name__ == "__main__":
  main()
