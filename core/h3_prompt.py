"""Wrap a short motion prompt in the official MiniMax H3 I2VA structure.

The Director node forwards the prompt verbatim (no system prefix), so a bare
phrase like "[0s-2s] lantern sways." reaches the model without the alignment
instruction and the three core fields it was trained on.
"""
from __future__ import annotations

import re

ALIGNMENT_LINE = (
    "For the target video, at 0.00 seconds into the target video, "
    "<Picture 1> (from [Shot 1]) is fully referenced."
)
DEFAULT_SOUNDSCAPE = (
    "Ambient environmental sound that matches the scene, "
    "with no dialogue, no narration, and no singing."
)
DEFAULT_MUSIC = "N/A"

_TIME_RANGE_RE = re.compile(r"\[\s*(\d+(?:\.\d+)?)\s*s\s*-\s*(\d+(?:\.\d+)?)\s*s\s*\]", re.IGNORECASE)


def _clock(seconds: float) -> str:
  mins = int(seconds // 60)
  return f"{mins:02d}:{seconds - mins * 60:06.3f}"


def _timeline_body(motion_prompt: str) -> str:
  text = (motion_prompt or "").strip()
  parts = _TIME_RANGE_RE.split(text)
  if len(parts) == 1:
    return text
  sentences = [parts[0].strip()] if parts[0].strip() else []
  for i in range(1, len(parts) - 2, 3):
    start, end, body = float(parts[i]), float(parts[i + 1]), parts[i + 2].strip()
    if body:
      sentences.append(f"From {_clock(start)} to {_clock(end)}, {body}")
  return " ".join(sentences)


def max_time_marker(motion_prompt: str) -> float:
  ends = [float(m.group(2)) for m in _TIME_RANGE_RE.finditer(motion_prompt or "")]
  return max(ends) if ends else 0.0


def build_i2va_prompt(
    motion_prompt: str,
    soundscape: str = DEFAULT_SOUNDSCAPE,
    music: str = DEFAULT_MUSIC,
) -> str:
  return (
      f"{ALIGNMENT_LINE}\n\n"
      f"integrated_multimodal_description: [Shot 1] {_timeline_body(motion_prompt)}\n\n"
      f"overall_soundscape: {soundscape}\n\n"
      f"non_diegetic_music: {music}"
  )
