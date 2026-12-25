"""Reference-to-video prompt builder."""
from __future__ import annotations

from .casting import _dialogue_sentence
from .visual import (
    DEFAULT_MUSIC,
    DEFAULT_SOUNDSCAPE,
    _adapt_style_for_h3,
    _timeline_body,
    normalize_camera_terms,
    _sanitize_h3_soundscape,
)


def build_r2va_prompt(
    motion_prompt: str,
    project: dict | None = None,
    soundscape: str = DEFAULT_SOUNDSCAPE,
    music: str = DEFAULT_MUSIC,
    narration: str = "",
    emotion: str = "",
    speaker: str = "",
    onscreen_speaker: str = "",
    subject_visible: bool = True,
    composition: str = "",
) -> str:
  """Full-reference (Ref2VA) prompt for a shot with an audio reference.

  Action, camera motion, and lip-sync dialogue directives are placed upfront in
  `detailed_description` so pi-H3 1.5 attends strongly to motion and mouth sync
  before reading long environmental atmosphere text.
  """
  proj = project or {}
  anchor = str(proj.get("character_anchor", "") or "").strip()
  h3_style = _adapt_style_for_h3(str(proj.get("style_suffix", "") or ""))
  narration = str(narration or "").strip()
  emotion = str(emotion or "").strip()
  speaker = str(speaker or "").strip()
  onscreen_speaker = str(onscreen_speaker or "").strip()

  has_subject = bool(subject_visible and anchor)
  on_screen_dialogue = bool(narration) and has_subject and (
      not onscreen_speaker or not speaker or speaker == onscreen_speaker
  )
  scene_soundscape = _sanitize_h3_soundscape(soundscape)

  subject_definitions = []
  if composition:
    subject_definitions.append(
        f"<Picture 1> is the first frame of [Shot 1], showing {composition.rstrip('.')}."
    )
  else:
    subject_definitions.append("<Picture 1> is the first frame of [Shot 1].")
  if has_subject:
    subject_definitions.append(f"<Subject 1> is {anchor.rstrip('.')}.")
  if on_screen_dialogue:
    subject_definitions.append(
        "<Audio 1> is the spoken dialogue of <Subject 1> (S1); it drives both the "
        "words and the lip movements of <Subject 1>."
    )
  elif narration:
    subject_definitions.append(
        "<Audio 1> is an off-screen spoken line heard over the scene; it does not "
        "belong to anyone visible in <Picture 1>."
    )

  if on_screen_dialogue:
    summary = (
        "[keyframe completion + audio reference] The target video opens on <Picture 1> "
        "and continues in one continuous shot, while <Audio 1> drives the spoken line "
        "and the matching lip movements of <Subject 1>."
    )
  elif narration:
    summary = (
        "[keyframe completion + audio reference] The target video opens on <Picture 1> "
        "and continues in one continuous shot, while <Audio 1> is heard as an "
        "off-screen line over the scene."
    )
  else:
    summary = (
        "[keyframe completion] The target video opens on <Picture 1> and continues in "
        "one continuous shot."
    )

  retention_analysis = [
      "<Picture 1> ([Shot 1] first frame): fully_preserved - the opening framing, "
      "setting, lighting and background stay the same throughout the clip."
  ]
  if has_subject:
    retention_analysis.append(
        "<Subject 1> (appears in [Shot 1]): fully_preserved - identical face, eyes, "
        "hair and outfit from <Picture 1>."
    )
  if narration:
    retention_analysis.append(
        "<Audio 1>: reference - the spoken content and its timing follow it; it is "
        "not copied as a soundtrack."
    )

  # 动作、口型与核心运镜置顶，避免长描述下的首尾注意力衰减
  shot_body = []
  timeline = _timeline_body(normalize_camera_terms(motion_prompt)).rstrip()
  if narration:
    dialogue = _dialogue_sentence(
        narration, emotion, on_screen_dialogue, has_subject, speaker
    )
    shot_body.append(dialogue[0].upper() + dialogue[1:])
  if timeline:
    shot_body.append(timeline)
  if composition:
    shot_body.append(f"The shot maintains the framing of {composition.rstrip('.')}.")

  detailed = ["[Shot 1] " + " ".join(shot_body)]
  if h3_style:
    detailed.append(f"Visual style and lighting: {h3_style.rstrip('.')}.")

  return (
      "subject_definitions:\n" + "\n".join(subject_definitions)
      + "\n\nsummary:\n" + summary
      + "\n\nretention_analysis:\n" + "\n".join(retention_analysis)
      + "\n\ndetailed_description:\n" + "\n".join(detailed)
      + f"\n\noverall_soundscape: {scene_soundscape}"
      + f"\n\nnon_diegetic_music: {music}"
  )
