"""Build Pika's six-section reference video brief."""
from __future__ import annotations

from dataclasses import dataclass

from .casting import _emotion_clause
from .visual import (
    DEFAULT_MUSIC,
    DEFAULT_SOUNDSCAPE,
    _adapt_style_for_h3,
    _timeline_body,
    normalize_camera_terms,
    _sanitize_h3_soundscape,
)


@dataclass(frozen=True)
class _ReferenceIntent:
  has_subject: bool
  has_identity_reference: bool
  has_audio: bool
  on_screen: bool
  offscreen_singer: bool
  reuse: bool
  closed: str


def _definitions(intent, anchor, narration, singing):
  definitions = []
  if intent.has_subject and intent.has_identity_reference:
    definitions.append(
        f"<Subject 1> is the main character whose identity and appearance are "
        f"defined by <Picture 1>: {anchor.rstrip('.')}."
    )
    definitions.append(
        "<Picture 2> is the shot-planning reference for [Shot 1], showing its "
        "setting, props, viewpoint, and subject placement."
    )
  elif intent.has_subject:
    definitions.append(
        f"<Subject 1> is the visible character represented in <Picture 1>: {anchor.rstrip('.')}."
    )
    definitions.append(
        "<Picture 1> is an appearance and shot-planning reference for <Subject 1>; "
        "the performance develops from its composition into continuous motion."
    )
  else:
    definitions.append(
        "<Picture 1> is the visual reference for the scene, subject appearance, "
        "and composition used in [Shot 1], guiding the scene as its action develops."
    )
  if intent.has_audio:
    if not narration:
      source = "the supplied audio for this shot; no words are specified"
    elif intent.on_screen:
      source = "the recorded vocal for <Subject 1> (S1)"
    elif intent.offscreen_singer:
      source = "the recorded vocal of the designated off-screen singer (S1)"
    elif singing:
      source = "the supplied soundtrack; its words are a timing cue, not an in-scene voice"
    else:
      source = "the supplied voiceover recording for the off-screen speaker (S1)"
    if not intent.reuse:
      source = "a timbre reference only; its words, signal and timing are not reused"
    definitions.append(f"<Audio 1> is {source}.")
  return definitions


def _summary(intent, duration):
  task_prefix = "reference generation"
  if intent.has_audio:
    task_prefix += " + audio reuse" if intent.reuse else " + audio reference"
  summary = (
      f"[{task_prefix}] Generate a {max(0.0, float(duration)):.2f}-second video "
      + (
          "guided by <Picture 1> for <Subject 1>'s identity and <Picture 2> for "
          "the shot's setting and composition. The described performance unfolds "
          "naturally within this visual plan."
          if intent.has_identity_reference else
          "guided by <Picture 1>. Preserve the referenced visual identity and scene "
          "while the described performance unfolds naturally."
      )
  )
  return summary


def _retention(intent, audio_relation, soundtrack_only):
  retention = []
  if intent.has_subject and intent.has_identity_reference:
    retention.append(
        "<Subject 1> (appears in [Shot 1]): fully_preserved - retain the same "
        "recognizable face, hair, clothing, body proportions, and defining details "
        "from <Picture 1>."
    )
    retention.append(
        "<Picture 2> ([Shot 1] scene reference): partially_preserved - retain the "
        "important setting, props, and composition cues while allowing the action "
        "and pose to change."
    )
  elif intent.has_subject:
    retention.append(
        "<Subject 1> (appears in [Shot 1]): fully_preserved - keep the same "
        "recognizable face, hair, clothing, proportions, and defining details "
        "from <Picture 1> while allowing the requested pose and action to change."
    )
  else:
    retention.append(
        "<Picture 1> ([Shot 1] visual reference): fully_preserved - retain its "
        "recognizable subject design, scene palette, and important composition cues."
    )
  if intent.has_audio:
    relationship = {
        "fully_copy": "reuse this supplied shot clip as its entire soundtrack; add no other audio",
        "partially_copy": ("reuse the corresponding time window of the supplied soundtrack without additional layers"
                           if soundtrack_only else "retain this recording as one layer in the final mix"),
        "reference": "borrow vocal timbre only, not the source words, signal or timing",
    }[audio_relation]
    retention.append(f"<Audio 1>: {audio_relation} - {relationship}.")
  return retention


def _visual_detail(intent, style, composition):
  detail = []
  if style:
    detail.append(f"The target video uses {style.rstrip('.')}.")
  else:
    detail.append(
        "The target video follows the visual style, lighting, and color palette "
        "established by the reference images."
    )
  detail.append(
      (
          "[Shot 1] Use <Picture 2> as the shot-planning reference for the setting, "
          "props, viewpoint, and subject placement; use <Subject 1> from <Picture 1> "
          "to guide the character's identity as the pose and action develop."
          if intent.has_identity_reference else
          "[Shot 1] Use <Picture 1> as the visual and shot-planning reference for "
          "the subject, scene, and composition as the performance develops."
      )
  )
  if composition:
    composition_ref = "<Picture 2>" if intent.has_identity_reference else "<Picture 1>"
    detail.append(
        f"{composition_ref} establishes the subject placement, setting, and key props: "
        f"{composition.rstrip('.')}."
    )
  if intent.has_subject:
    detail.append(
        (
            "Keep <Subject 1>'s face, hair, clothing, proportions, and distinctive "
            "features consistent with <Picture 1>, while pose, gaze, and expression "
            "change as required by the described performance."
            if intent.has_identity_reference else
            "Keep <Subject 1>'s face, hair, clothing, proportions, and distinctive "
            "features consistent with the reference while pose, gaze, and expression "
            "change as required by the described performance."
        )
    )
  return detail


def _describe_delivery(detail, intent, narration, singing, emotion):
  if intent.has_audio and narration:
    line = f"<d>[Chinese] {narration}</d>"
    if not intent.reuse:
      # Target words are supplied by the caller, not transcribed from the guide.
      if intent.on_screen:
        verb = "sings" if singing else "speaks"
        detail.append(f"<Subject 1> (S1) {verb} the target line: {line} "
                      "The mouth follows that line naturally. The sample provides timbre only.")
      elif singing:
        detail.append(f"The sample supplies only vocal character, not the recorded performance. {intent.closed}")
      else:
        detail.append(f"The narrator (S1) says in an off-screen voiceover: {line} {intent.closed} "
                      "The voice sample supplies timbre only.")
    elif intent.on_screen:
      verb = "sings" if singing else "speaks"
      tone = _emotion_clause(emotion)
      delivery = f" with {tone}" if tone else ""
      detail.append(f"<Subject 1> (S1) {verb}{delivery}: {line} "
                    "Match this person's mouth movements to the vocal syllables and pauses "
                    "in <Audio 1>. The lips settle when the line ends. "
                    "Anyone else in the frame listens with lips closed.")
    elif singing and not intent.offscreen_singer:
      detail.append(f"The soundtrack <Audio 1> reaches the cue {line} "
                    f"The cue belongs to the recording alone. {intent.closed}")
    elif intent.offscreen_singer:
      detail.append(f"The designated off-screen singer (S1) sings: {line} {intent.closed} "
                    "The vocal is heard from <Audio 1>.")
    else:
      detail.append(f"The narrator (S1) says in an off-screen voiceover: {line} {intent.closed} "
                    "The spoken line is heard from <Audio 1>.")
  elif intent.has_audio:
    cue = "Follow the supplied <Audio 1> for this interval." if intent.reuse else "No target words are specified."
    detail.append(f"{cue} {intent.closed}")
  elif narration:
    # Post-mixed comic VO is intentionally *not* uploaded to the video model.
    # Describe the visual constraint only: no audio label or instruction to voice new lines.
    detail.append(f"An off-screen voiceover is added in post-production. {intent.closed}")


def build_pika_ref2va_prompt(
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
    duration: float = 5.0,
    audio_reference: bool = False,
    singing: bool = False,
    identity_reference: bool = False,
    *, audio_relation: str = "reference", sync_visible: bool | None = None,
    soundtrack_only: bool = False,
) -> str:
  """Pika H3 Flex Ref2VA prompt; the still is a reference, not a fixed first frame."""
  proj = project or {}
  anchor = str(proj.get("character_anchor", "") or "").strip()
  if subject_visible and not anchor:
    anchor = "the person shown in <Picture 1>"
  style = _adapt_style_for_h3(str(proj.get("style_suffix", "") or ""))
  narration = str(narration or "").strip()
  speaker = str(speaker or "").strip()
  onscreen_speaker = str(onscreen_speaker or "").strip()
  has_subject = bool(subject_visible)
  has_identity_reference = bool(identity_reference and has_subject)
  # A real attached track may contain an instrumental / untranscribed interval.
  # Audio intent describes the supplied signal; it does not copy or synthesize media.
  has_audio = bool(audio_reference)
  if has_audio and audio_relation not in ("fully_copy", "partially_copy", "reference"):
    raise ValueError(f"未知 Pika 音频用途：{audio_relation}")
  on_screen = bool(has_audio and narration and has_subject and sync_visible is not False
                   and (not onscreen_speaker or not speaker or speaker == onscreen_speaker))
  offscreen_singer = bool(singing and not on_screen and speaker
                          and (not has_subject or speaker != onscreen_speaker))
  closed = ("Any visible listeners keep their lips closed, reacting with their eyes and posture."
            if has_subject else
            "If anyone is visible, their lips stay closed; do not introduce a performer.")
  reuse = has_audio and audio_relation in ("fully_copy", "partially_copy")

  intent = _ReferenceIntent(has_subject, has_identity_reference, has_audio, on_screen,
                            offscreen_singer, reuse, closed)
  definitions = _definitions(intent, anchor, narration, singing)
  summary = _summary(intent, duration)
  retention = _retention(intent, audio_relation, soundtrack_only)
  detail = _visual_detail(intent, style, composition)
  _describe_delivery(detail, intent, narration, singing, emotion)
  body = _timeline_body(normalize_camera_terms(motion_prompt)).strip()
  if body:
    detail.append(body)

  if reuse and (audio_relation == "fully_copy" or soundtrack_only):
    # Do not contradict a complete shot soundtrack with a second score or new ambience.
    soundscape = "Retain any ambience already present in <Audio 1>; add no other sounds."
    music = "Keep any music in the supplied <Audio 1>; no additional score."

  return (
      "subject_definitions:\n" + "\n".join(definitions)
      + "\n\nsummary:\n" + summary
      + "\n\nretention_analysis:\n" + "\n".join(retention)
      + "\n\ndetailed_description:\n" + "\n".join(detail)
      + f"\n\noverall_soundscape: {_sanitize_h3_soundscape(soundscape)}"
      + f"\n\nnon_diegetic_music: {music}"
  )


def authored_dialogue_direction(mode, speaker, listeners):
  """Advisory Pika brief fragment, never submitted or used to bind audio."""
  if mode == "none":
    return "No synchronized speech or singing in this shot; keep natural silent acting."
  if mode == "voiceover":
    delivery = "The approved <Audio 1> is an off-screen voiceover; faces in frame do not mouth its words."
  else:
    action = "singing" if mode == "singing" else "spoken syllables"
    delivery = (f"Only the designated <Subject 1> ({speaker}) follows the recorded {action} and pauses in "
                "<Audio 1>; relax the mouth between vocal passages. Keep the active mouth visible.")
  if listeners and mode != "voiceover":
    delivery += f" Visible listeners ({', '.join(listeners)}) react without mouthing the line."
  return delivery
