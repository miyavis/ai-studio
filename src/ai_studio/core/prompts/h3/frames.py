"""Prompt builders for first-frame and first/last-frame video."""
from __future__ import annotations

from .casting import DEFAULT_SPEAKER_PROFILE, SPEAKER_PROFILES, _emotion_clause
from .visual import (
    ALIGNMENT_LINE,
    DEFAULT_MUSIC,
    DEFAULT_SOUNDSCAPE,
    _adapt_style_for_h3,
    _timeline_body,
    normalize_camera_terms,
    _sanitize_h3_soundscape,
)


def build_i2va_prompt(
    motion_prompt: str,
    soundscape: str = DEFAULT_SOUNDSCAPE,
    music: str = DEFAULT_MUSIC,
    style: str = "",
    subject: str = "",
    composition: str = "",
) -> str:
  """I2VA prompt: instruction line, then the three core fields."""
  body = _timeline_body(normalize_camera_terms(motion_prompt))
  h3_style = _adapt_style_for_h3(style)
  opening = []
  if h3_style:
    opening.append(h3_style.rstrip(".") + ".")
  if composition:
    opening.append("The shot opens on " + str(composition).strip().rstrip(".") + ".")
  if subject:
    opening.append(
        "The subject seen in <Picture 1> - " + str(subject).strip().rstrip(".")
        + " - keeps the same face, hair, outfit and proportions through the whole clip."
    )
  head = (" ".join(opening) + " ") if opening else ""
  clean_sound = _sanitize_h3_soundscape(soundscape)
  return (
      f"{ALIGNMENT_LINE}\n\n"
      f"integrated_multimodal_description: [Shot 1] {head}{body}\n\n"
      f"overall_soundscape: {clean_sound}\n\n"
      f"non_diegetic_music: {music}"
  )


def build_fl2va_prompt(
    motion_prompt: str,
    duration: float,
    soundscape: str = DEFAULT_SOUNDSCAPE,
    music: str = DEFAULT_MUSIC,
    style: str = "",
    subject: str = "",
    narration: str = "",
    speaker: str = "",
    emotion: str = "",
    native_dialogue: bool = False,
    visual_only: bool = False,
    opening_description: str = "",
    ending_description: str = "",
) -> str:
  """FL2VA prompt: anchor the opening and ending images, then describe their path."""
  body = _timeline_body(normalize_camera_terms(motion_prompt)).strip()
  seconds = max(0.0, float(duration))
  h3_style = _adapt_style_for_h3(style)
  opening = []
  if h3_style:
    opening.append(h3_style.rstrip(".") + ".")
  if subject:
    opening.append(
        "The same " + str(subject).strip().rstrip(".")
        + " remains visually consistent in face, hair, clothing and proportions."
    )
  start = "The shot starts in the exact scene, pose and composition established by <Picture 1>."
  transition = (
      "The visible action develops continuously in one unbroken shot. " + body
  )
  speech = ""
  line = (narration or "").strip()
  if native_dialogue and not visual_only and line:
    profile = SPEAKER_PROFILES.get(speaker, DEFAULT_SPEAKER_PROFILE)
    clause = _emotion_clause(emotion)
    delivery = f" with {clause}" if clause else ""
    speech = (
        f" The {profile} (S1) says{delivery}: "
        f"<d>[Chinese] {line}</d> The visible speaker's mouth moves naturally "
        "with the generated line and settles closed when the line ends."
    )
  clean_sound = _sanitize_h3_soundscape(soundscape)
  ending = (
      "The action then resolves into the final pose, object state and composition "
      "shown by <Picture 2> at the end of the shot."
  )
  if visual_only:
    if opening_description.strip():
      start += " Opening composition: " + opening_description.strip()
    if ending_description.strip():
      ending += " Final composition: " + ending_description.strip()
  body_text = " ".join(opening + [start, transition + speech, ending]).strip()
  alignment = (
      "How the reference pictures align with the target video — Picture 1 "
      "(from Shot 1) aligns with the 0.00-second mark of the target video; "
      f"Picture 2 (from Shot 1) aligns with the {seconds:.2f}-second mark "
      "of the target video."
  )
  if visual_only:
    return f"{alignment}\n\nintegrated_multimodal_description: [Shot 1] {body_text}"
  return (
      f"{alignment}\n\n"
      f"integrated_multimodal_description: [Shot 1] {body_text}\n\n"
      f"overall_soundscape: {clean_sound}\n\n"
      f"non_diegetic_music: {music}"
  )
