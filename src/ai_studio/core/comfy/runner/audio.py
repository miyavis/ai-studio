"""Existing audio workflow adapter."""

import random
import re
from pathlib import Path
from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.template import find_nodes, set_params
from .common import _copy_audio


INSTRUMENTAL_MARKER_RE = re.compile(r"^\s*\[instrumental\]\s*$", re.IGNORECASE)


def _apply_acestep_params(
    wf: dict,
    tags: str,
    lyrics: str,
    duration: float,
    bpm: int = 0,
    keyscale: str = "",
    use_lm: bool = True,
    seed: int | None = None,
) -> int:
  effective_seed = int(seed) if seed else random.randint(1, 2**32 - 1)
  text = (lyrics or "").strip()
  instrumental = not text or bool(INSTRUMENTAL_MARKER_RE.match(text))
  for _key, node in find_nodes(wf, "acestep"):
    set_params(node, "tags", tags)
    set_params(node, "prompt", tags)
    set_params(node, "lyrics", lyrics)
    set_params(node, "duration", float(duration))
    if instrumental:
      set_params(node, "language", "unknown")
    elif not str(node.get("inputs", {}).get("language") or "").strip():
      set_params(node, "language", "zh" if re.search(r"[\u4e00-\u9fff]", text) else "unknown")
    if bpm:
      set_params(node, "bpm", int(bpm))
    if keyscale:
      set_params(node, "keyscale", keyscale)
    set_params(node, "audio_codes", bool(use_lm))
  for node in wf.values():
    set_params(node, "seed", effective_seed)
  return effective_seed


def run_acestep(
    wf_path: Path,
    tags: str,
    lyrics: str,
    duration: float,
    dst: Path,
    bpm: int = 0,
    keyscale: str = "",
    use_lm: bool = True,
    seed: int | None = None,
) -> bool:
  if not wf_path.exists():
    return False
  wf = comfy.load_json_tolerant(wf_path)
  effective_seed = _apply_acestep_params(
      wf, tags, lyrics, duration, bpm=bpm, keyscale=keyscale, use_lm=use_lm, seed=seed
  )
  print(f"  [配乐] seed={effective_seed}" + ("（固定复现）" if seed else "（随机，重跑会换编曲）"))

  pid = comfy.queue_prompt(wf)
  hist = comfy.wait_for_completion(pid)
  return _copy_audio(hist, dst)
