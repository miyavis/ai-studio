"""Common ComfyUI job settings and output promotion."""

import shutil
from pathlib import Path
from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.template import matches


TASK_TIMEOUT_SEC = int(comfy.CFG.get("task_timeout_sec", 14400) or 14400)
FORCE_SHOTS = {int(i) for i in ((comfy.CFG.get("render_cache") or {}).get("force_shots") or [])}


def target_resolution(wf_path: Path) -> tuple[int, int] | None:
  if not wf_path.exists():
    return None
  wf = comfy.load_json_tolerant(wf_path)
  director = None
  fallback = None
  for node in wf.values():
    inputs = node.get("inputs", {}) or {}
    w, h = inputs.get("width"), inputs.get("height")
    if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
      pair = (w, h)
      if matches(node, "director"):
        director = pair
      elif fallback is None:
        fallback = pair
  return director or fallback


def _copy_audio(history: dict, dst: Path) -> bool:
  copied = False
  for out in history.get("outputs", {}).values():
    for audio in out.get("audio") or out.get("audios") or []:
      src = comfy.output_dir() / audio.get("subfolder", "") / audio["filename"]
      final_dst = dst.with_suffix(src.suffix or dst.suffix or ".flac")
      if src.exists():
        shutil.copy2(src, final_dst)
        print(f"  -> 音频已保存至: {final_dst}")
        copied = True
  return copied


def _copy_images(history: dict, dst: Path) -> bool:
  copied = False
  for out in history.get("outputs", {}).values():
    for img in out.get("images") or []:
      src = comfy.output_dir() / img.get("subfolder", "") / img["filename"]
      if src.exists():
        shutil.copy2(src, dst)
        copied = True
  return copied


def _copy_videos(history: dict, dst: Path) -> bool:
  copied = False
  for out in history.get("outputs", {}).values():
    for item in (out.get("videos") or out.get("gifs") or out.get("images") or []):
      filename = str(item.get("filename", ""))
      if not filename.lower().endswith((".mp4", ".webm", ".mov", ".mkv")):
        continue
      src = comfy.output_dir() / item.get("subfolder", "") / filename
      if src.exists():
        shutil.copy2(src, dst)
        copied = True
  return copied
