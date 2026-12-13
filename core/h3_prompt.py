"""Build MiniMax H3 prompts that follow the official prompt structure.

base modes (T2VA / I2VA / FL2VA / L2VA)
    instruction line + integrated_multimodal_description + overall_soundscape
    + non_diegetic_music
full-reference mode (Ref2VA)
    subject_definitions + summary + retention_analysis + detailed_description
    + overall_soundscape + non_diegetic_music
"""
from __future__ import annotations

import re

ALIGNMENT_LINE = (
    "For the target video, at 0.00 seconds into the target video, "
    "<Picture 1> (from [Shot 1]) is fully referenced."
)
DEFAULT_SOUNDSCAPE = (
    "The room tone of the space on screen continues under the whole shot, "
    "carried by slow moving air, the faint rustle of clothing and the small "
    "physical sounds of whatever moves in frame."
)
DEFAULT_MUSIC = "N/A"

SPEAKER_PROFILES = {
    "旁白": "a mature male narrator with a steady, low-pitched, story-telling voice",
    "男主": "a young man with a deep, restrained, commanding voice",
    "女主": "a young woman with a clear, bright, expressive voice",
    "反派": "an adult man with a low, cold, arrogant voice",
    "萝莉": "a young girl with a light, crisp, lively voice",
    "老者": "an elderly man with a hoarse, deep, weathered voice",
}
DEFAULT_SPEAKER_PROFILE = "an off-screen voice with a steady, natural delivery"

_CAMERA_REWRITES = (
    (r"\bdoll(?:y|ies)\s*zoom\b(\s*\([^)]*\))?", None),
    (r"\bdolly\s+lateral\b", "truck"),
    (r"\blateral\s+dolly\b", "truck"),
    (r"\bdoll(?:y|ies)\s+in\b", "push in"),
    (r"\bdoll(?:y|ies)\s+out\b", "pull out"),
    (r"\bcrane(?:s)?\s+up\b", "pedestal up"),
    (r"\bcrane(?:s)?\s+down\b", "pedestal down"),
    (r"\bwhip[\s-]?pan\s+(right|left)\b", r"pan \1 at fast speed"),
    (r"\bwhip[\s-]?pan\b", "pan at fast speed"),
    (r"\borbit\b", "arc shot"),
)

LOCKED_OFF_PHRASES = (
    "stays locked off",
    "no zoom and no push-in",
    "camera move stays slow and minimal",
    "framing close to the first frame",
    "same framing and lens as the first frame",
    "settles back into stillness before the cut",
    "motion begins almost still",
    "no camera movement",
    "camera does not move",
    "without any camera movement",
)

CAMERA_MOTION_PATTERNS = (
    r"\bpush(?:es|ing)?\s+in\b",
    r"\bpull(?:s|ing)?\s+out\b",
    r"\bpan(?:s|ned|ning)?\b",
    r"\btruck(?:s|ed|ing)?\b",
    r"\btilt(?:s|ed|ing)?\b",
    r"\bpedestal(?:s|ed|ing)?\b",
    r"\barc(?:s|ed|ing)?\s+(?:shot|around|over)\b",
    r"\btracking\s+shot\b",
    r"\btracks?\b",
    r"\bzoom(?:s|ed|ing)?\b",
    r"\bstatic\s+shot\b",
    r"\bshake(?:s)?\b",
    r"\bpov\b",
    r"\broll(?:s|ed|ing)?\b",
)

_TIME_RANGE_RE = re.compile(r"\[\s*(\d+(?:\.\d+)?)\s*s\s*-\s*(\d+(?:\.\d+)?)\s*s\s*\]", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_DIALOGUE_BAN_RE = re.compile(
    r",?\s*with\s+no\s+dialogue(?:\s*,\s*no\s+narration)?(?:\s*,?\s*and\s+no\s+singing)?"
    r"|,?\s*no\s+dialogue\b"
    r"|,?\s*no\s+narration\b"
    r"|,?\s*no\s+singing\b",
    re.IGNORECASE,
)
# MiniMax H3 官方建议：少用 cinematic / beautiful 等抽象画质形容词，保留光影与色彩基调
_H3_ABSTRACT_STYLE_RE = re.compile(
    r"\b(?:cinematic|photorealistic|hyperrealistic|stunning|beautiful|gorgeous|breathtaking|masterpiece)\b",
    re.IGNORECASE,
)


def _adapt_style_for_h3(style: str) -> str:
  """Strip abstract T2I adjectives that weaken physical motion in MiniMax H3."""
  if not style:
    return ""
  cleaned = _H3_ABSTRACT_STYLE_RE.sub("", style)
  cleaned = re.sub(r"\s{2,}", " ", cleaned)
  cleaned = re.sub(r"\s*,\s*,+", ", ", cleaned).strip(" ,.")
  return cleaned


def _timeline_body(motion_prompt: str) -> str:
  """Fold legacy `[0s-2s]` beats into one continuous prose sentence."""
  text = (motion_prompt or "").strip()
  parts = _TIME_RANGE_RE.split(text)
  if len(parts) == 1:
    return text
  beats = [parts[0].strip()] if parts[0].strip() else []
  for i in range(1, len(parts) - 2, 3):
    body = parts[i + 2].strip()
    if body:
      beats.append(body)
  if not beats:
    return ""
  return ", then ".join(b.rstrip(". ") for b in beats) + "."


def max_time_marker(motion_prompt: str) -> float:
  ends = [float(m.group(2)) for m in _TIME_RANGE_RE.finditer(motion_prompt or "")]
  return max(ends) if ends else 0.0


def normalize_camera_terms(text: str) -> str:
  """Rewrite free-form camera wording into the official H3 motion vocabulary."""
  out = text or ""
  for pattern, replacement in _CAMERA_REWRITES:
    if replacement is None:
      out = re.sub(
          pattern,
          lambda m: "push in while zooming out" + (m.group(1) or ""),
          out,
          flags=re.IGNORECASE,
      )
      continue
    out = re.sub(pattern, replacement, out, flags=re.IGNORECASE)
  return out


def has_camera_motion(motion_prompt: str) -> bool:
  text = motion_prompt or ""
  return any(re.search(p, text, re.IGNORECASE) for p in CAMERA_MOTION_PATTERNS)


def locked_off_phrases(motion_prompt: str) -> list[str]:
  text = (motion_prompt or "").lower()
  return [phrase for phrase in LOCKED_OFF_PHRASES if phrase in text]


def first_frame_clause(keyframe_prompt: str, limit: int = 200) -> str:
  """Compress a keyframe prompt into one opening-composition clause."""
  text = re.sub(r"\s+", " ", (keyframe_prompt or "").strip())
  if not text:
    return ""
  if len(text) > limit:
    text = text[:limit].rsplit(",", 1)[0].strip().rstrip(".") + "."
  return text.rstrip(".")


def infer_onscreen_speaker(anchor: str) -> str:
  low = (anchor or "").lower()
  if re.search(r"\b(man|boy|male|guy|gentleman|swordsman|his|he)\b", low):
    return "男主"
  if re.search(r"\b(woman|girl|lady|female|dame|her|she)\b", low):
    return "女主"
  return "女主"


def resolve_voice_mode(project: dict | None, shot: dict | None) -> tuple[str, str, bool]:
  """Decide how a shot is voiced: `r2v` (lips on screen) or `i2v` (post-mixed)."""
  proj = project or {}
  item = shot or {}
  onscreen = (
      str(proj.get("onscreen_speaker") or "").strip()
      or infer_onscreen_speaker(str(proj.get("character_anchor", "") or ""))
  )
  speaker = str(item.get("speaker") or "").strip()
  narration = str(item.get("narration") or "").strip()
  subject_visible = not bool(item.get("no_anchor"))
  lip_sync = item.get("lip_sync")
  if isinstance(lip_sync, bool):
    wants_lip_sync = lip_sync and subject_visible
  else:
    wants_lip_sync = (
        subject_visible
        and bool(narration)
        and (not speaker or speaker == onscreen)
    )
  return ("r2v" if wants_lip_sync else "i2v"), onscreen, subject_visible


def _emotion_clause(emotion: str) -> str:
  """Only inject English delivery cues into H3 prompts; skip raw Chinese text."""
  clean = (emotion or "").strip()
  if not clean or _CJK_RE.search(clean):
    return ""
  return clean


def _dialogue_sentence(narration: str, emotion: str, on_screen: bool,
                       subject_visible: bool, speaker: str) -> str:
  line = f"<d>[Chinese] {narration}</d>"
  if on_screen:
    clause = _emotion_clause(emotion)
    says = f" says {clause}," if clause else " says,"
    return (
        f"<Subject 1> (S1){says} {line}. "
        "<Subject 1>'s lips move precisely with every syllable of <Audio 1>, "
        "opening and closing naturally to match the dialogue; when the line ends, "
        "the lips return to a relaxed closed position."
    )
  profile = SPEAKER_PROFILES.get(speaker, DEFAULT_SPEAKER_PROFILE)
  text = f"{profile} (S1) says in an off-screen voiceover: {line}"
  if subject_visible:
    return text + " while <Subject 1>'s lips remain completely closed."
  return text + "."


def sanitize_h3_soundscape(text: str) -> str:
  """Strip negative dialogue/singing ban lists from soundscape (H3 runs at cfg 1)."""
  cleaned = _DIALOGUE_BAN_RE.sub("", text or "").strip()
  while cleaned.endswith(","):
    cleaned = cleaned[:-1].strip()
  return cleaned or DEFAULT_SOUNDSCAPE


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
  clean_sound = sanitize_h3_soundscape(soundscape)
  return (
      f"{ALIGNMENT_LINE}\n\n"
      f"integrated_multimodal_description: [Shot 1] {head}{body}\n\n"
      f"overall_soundscape: {clean_sound}\n\n"
      f"non_diegetic_music: {music}"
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
  scene_soundscape = sanitize_h3_soundscape(soundscape)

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
