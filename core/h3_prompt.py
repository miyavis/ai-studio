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


def build_r2va_prompt(
    motion_prompt: str,
    project: dict | None = None,
    soundscape: str = DEFAULT_SOUNDSCAPE,
    music: str = DEFAULT_MUSIC,
    narration: str = "",
    emotion: str = "",
) -> str:
  """Official MiniMax H3 Ref2VA prompt structure for pi-H3 1.5.

  1.5 is much more prompt-sensitive than 1.0: short/loose prompts can be worse
  than 1.0. We follow the official structure exactly -- subject_definitions,
  summary, retention_analysis, detailed_description (with `<d>[Chinese].../d>`
  dialogue + emotion), overall_soundscape, non_diegetic_music.
  """
  proj = project or {}
  anchor = str(proj.get("character_anchor", "") or "").strip()
  style = str(proj.get("style_suffix", "") or "").strip()
  negative = str(proj.get("negative_prompt", "") or "").strip()
  narration = str(narration or "").strip()
  emotion = str(emotion or "").strip()
  spoken = ""
  if narration:
    mood = f"with {emotion}, " if emotion else ""
    spoken = (
        f" <Subject 1> (S1) speaks {mood}<d>[Chinese] {narration}</d>. "
        "Her lips move precisely with every syllable of <Audio 1>, opening "
        "and closing naturally to match the dialogue; when the line ends, "
        "her lips return to a relaxed closed position."
    )
  return (
      "subject_definitions:\n"
      f"<Subject 1> is {anchor or 'the person shown in <Picture 1>'}.\n"
      "<Picture 1> is the ONLY visual anchor for <Subject 1>: preserve her exact "
      "face shape, eye colour, hair, outfit, age and setting. Do NOT change "
      "identity, outfit, age or location.\n"
      "<Subject 1> maintains consistent facial features, identical hairstyle and outfit from the initial frame."
      "<Audio 1> is <Subject 1>'s spoken dialogue; it drives her words and "
      "mouth movements.\n\n"
      "summary:\n"
      "[reference generation + audio reference] The target video keeps "
      "<Subject 1> and <Picture 1> exactly, while <Audio 1> drives her speech "
      "and synchronized lip movements.\n\n"
      "retention_analysis:\n"
      "<Subject 1> (appears in [Shot 1]): fully_preserved - identical face, "
      "eyes, hair and outfit from <Picture 1>.\n"
      "<Picture 1>: fully_preserved - camera framing, setting, lighting and "
      "background stay the same throughout the clip.\n"
      "<Audio 1>: reference - the spoken words and lip motions follow it.\n"
      "absolutely identical face shape, eye colour, hair length, clothing color and background layout from <Picture 1>. No drift allowed across frames.\n\n"
      "detailed_description:\n"
      "The subject maintains exact same facial features and clothing as <Picture 1>.\n"
      f"The target video is {style or 'a cinematic live-action shot'}.\n"
      f"[Shot 1] {_timeline_body(motion_prompt)}.{spoken}"
      + (f" Strictly avoid: {negative}." if negative else "")
      + f"\n\noverall_soundscape: {soundscape}\n\nnon_diegetic_music: {music}"
  )
