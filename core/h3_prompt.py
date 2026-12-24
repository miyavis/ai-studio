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
from math import isclose
from .h3_grid import h3_frames_for_duration
from dataclasses import dataclass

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
  """Return the continuous shot description."""
  return (motion_prompt or "").strip()


def normalize_camera_terms(text: str) -> str:
  """Rewrite free-form camera wording into the official H3 motion vocabulary."""
  out = text or ""
  for pattern, replacement in _CAMERA_REWRITES:
    if replacement is None:
      out = re.sub(
          pattern,
          lambda m: "push in at fast speed" + (m.group(1) or ""),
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


def first_frame_clause(keyframe_prompt: str, limit: int = 500) -> str:
  """Compress a keyframe prompt into one opening-composition clause."""
  text = re.sub(r"\s+", " ", (keyframe_prompt or "").strip())
  if not text:
    return ""
  if len(text) > limit:
    text = text[:limit].rsplit(",", 1)[0].strip().rstrip(".") + "."
  return text.rstrip(".")


def tailframe_prompt(shot: dict, project: dict | None = None) -> str:
  """Build an end-frame image prompt from an explicit prompt or the final action beat.

  ``keyframe_end_t2i_prompt`` is the precise per-shot override. When it is not
  supplied, use the last described action as the endpoint and let the opening
  frame act as the image reference for the image model.
  """
  item = shot or {}
  explicit = str(item.get("keyframe_end_t2i_prompt") or "").strip()
  if explicit:
    return explicit
  motion = _timeline_body(str(item.get("h3_motion_prompt") or "")).strip()
  if not motion:
    return ""
  # Usually the final clause after "then" states the action's terminal state.
  endpoint = re.split(r"\bthen\b", motion, flags=re.IGNORECASE)[-1].strip(" ,.;")
  if not endpoint:
    endpoint = motion
  return (
      "Final still from the same shot as the reference image. Preserve the same "
      "subjects, identity, clothing, props, scene, lighting and visual style. "
      f"Show the action at its completed endpoint: {endpoint}. "
      "Depict a coherent settled composition at the end of the camera move."
  )


def infer_onscreen_speaker(anchor: str) -> str:
  low = (anchor or "").lower()
  if re.search(r"\b(man|boy|male|guy|gentleman|swordsman|his|he)\b", low):
    return "男主"
  if re.search(r"\b(woman|girl|lady|female|dame|her|she)\b", low):
    return "女主"
  return "女主"


def has_song_vocals(project: dict | None) -> bool:
  """Return whether the project music field contains lyrics rather than an instrumental cue."""
  music = (project or {}).get("music") or {}
  lyrics = str(music.get("lyrics") or "").strip()
  return bool(lyrics and lyrics.lower() not in ("[instrumental]", "instrumental"))


@dataclass(frozen=True)
class ShotCast:
  # None means the legacy project identity; () is a deliberate empty frame.
  members: tuple[str, ...] | None
  subject: str
  onscreen_speaker: str
  visible: bool

  def frame_clause(self) -> str:
    if self.members is None:
      return ""
    if not self.members:
      return "The frame is unoccupied."
    return "Visible cast: " + ". ".join(self.members) + "."

  def prompt_project(self, project: dict) -> dict:
    """Give the prompt builder the selected identity, not the global lead."""
    return project if self.members is None else {**project, "character_anchor": self.subject}

  def motion_prompt(self, motion: str) -> str:
    """Add the empty-frame or ensemble clause used by rendering and lint."""
    if self.members is not None and len(self.members) != 1:
      return motion.rstrip() + " " + self.frame_clause()
    return motion


def resolve_shot_cast(project: dict | None, shot: dict | None) -> ShotCast:
  """Resolve visual identity for image/video and choose the actual visible speaker."""
  proj, item = project or {}, shot or {}
  if "cast" not in item:
    anchor = str(proj.get("character_anchor") or "").strip()
    speaker = str(proj.get("onscreen_speaker") or "").strip() or infer_onscreen_speaker(anchor)
    return ShotCast(None, anchor, speaker, not bool(item.get("no_anchor")))
  ids = item["cast"]
  if not isinstance(ids, list) or any(not isinstance(i, str) or not i.strip() for i in ids):
    raise ValueError("shot.cast 必须是角色 ID 字符串列表")
  if not ids:
    return ShotCast((), "", "", False)
  if len(set(ids)) != len(ids):
    raise ValueError("shot.cast 含重复角色 ID")
  visual_assets = proj.get("visual_assets") or {}
  if not isinstance(visual_assets, dict):
    raise ValueError("visual_assets 必须为对象")
  assets = visual_assets.get("characters") or {}
  if not isinstance(assets, dict):
    raise ValueError("visual_assets.characters 必须为对象")
  members = []
  names = []
  primary = 0
  speaker = str(item.get("speaker") or "").strip()
  for idx, asset_id in enumerate(ids):
    asset = assets.get(asset_id, {})
    if not isinstance(asset, dict):
      raise ValueError(f"visual_assets.characters.{asset_id} 必须为对象")
    name = str(asset.get("name") or "").strip() or asset_id
    details = [str(asset.get(k) or "").strip() for k in ("description", "outfit")]
    members.append("; ".join(x for x in [name, *details] if x))
    names.append(name)
    if speaker and speaker.casefold() in (name.casefold(), asset_id.casefold()):
      primary = idx
      names[idx] = speaker  # retain the spelling used in the shot dialogue
  return ShotCast(tuple(members), members[primary], names[primary], True)


def resolve_voice_mode(project: dict | None, shot: dict | None, *, cast: ShotCast | None = None) -> tuple[str, str, bool]:
  """Decide how a shot is voiced: `r2v` (lips on screen) or `i2v` (post-mixed)."""
  item = shot or {}
  cast = cast or resolve_shot_cast(project, shot)
  onscreen = cast.onscreen_speaker
  speaker = str(item.get("speaker") or "").strip()
  narration = str(item.get("narration") or "").strip()
  subject_visible = cast.visible
  lip_sync = item.get("lip_sync")
  if isinstance(lip_sync, bool):
    wants_lip_sync = lip_sync and subject_visible and (
        cast.members is None or not speaker or speaker == onscreen
    )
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
  if native_dialogue and line:
    profile = SPEAKER_PROFILES.get(speaker, DEFAULT_SPEAKER_PROFILE)
    clause = _emotion_clause(emotion)
    delivery = f" with {clause}" if clause else ""
    speech = (
        f" The {profile} (S1) says{delivery}: "
        f"<d>[Chinese] {line}</d> The visible speaker's mouth moves naturally "
        "with the generated line and settles closed when the line ends."
    )
  clean_sound = sanitize_h3_soundscape(soundscape)
  ending = (
      "The action then resolves into the final pose, object state and composition "
      "shown by <Picture 2> at the end of the shot."
  )
  body_text = " ".join(opening + [start, transition + speech, ending]).strip()
  alignment = (
      "How the reference pictures align with the target video — Picture 1 "
      "(from Shot 1) aligns with the 0.00-second mark of the target video; "
      f"Picture 2 (from Shot 1) aligns with the {seconds:.2f}-second mark "
      "of the target video."
  )
  return (
      f"{alignment}\n\n"
      f"integrated_multimodal_description: [Shot 1] {body_text}\n\n"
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


def mv_mix_frames(durations: list, total: float, fps: int) -> list[int]:
  """Single source of truth for how MV composition rounds/corrects shot slots."""
  frames = [max(1, int(round(float(d) * fps))) for d in durations]
  if frames:
    frames[-1] = max(1, frames[-1] + max(1, int(round(total * fps))) - sum(frames))
  return frames


def pika_mv_audio_relations(shots: list, durations: list, fps: int) -> dict:
  """Compare each *supplied* excerpt against its actual frame-rounded final slot.

  The MV preparation step guarantees sum(durations) is the original track's
  duration. Before ASR, callers can use the authored durations as an estimate.
  The slicer writes times to millisecond precision; for everything else default
  conservatively to partial reuse (including padded tails or a shifted start).
  """
  total = sum(durations)
  if len(shots) != len(durations):
    raise ValueError("镜头数与时长数不匹配")
  final_frames = mv_mix_frames(durations, total, fps)
  src_start, output_start, result = 0.0, 0, {}
  for shot, dur, slot in zip(shots, durations, final_frames):
    render_frames = h3_frames_for_duration(dur, fps)
    begin, length = round(src_start, 3), round(render_frames / fps, 3)
    exact = (slot == render_frames and
             isclose(begin, output_start / fps, rel_tol=0, abs_tol=0.00051) and
             begin + length <= total + 0.00101)
    result[shot["shot_id"]] = "fully_copy" if exact else "partially_copy"
    src_start += dur
    output_start += slot
  return result


def pika_planned_relations(project: dict, production_kind: str | None, fps: int = 24) -> dict:
  """Preflight estimate only; the render path uses measured post-ASR durations."""
  mv = production_kind == "mv" if production_kind is not None else has_song_vocals(project)
  if not mv:
    return {}
  rows = [s for s in project.get("shots", []) if isinstance(s, dict) and type(s.get("shot_id")) is int]
  rows.sort(key=lambda shot: shot["shot_id"])
  try:
    return pika_mv_audio_relations(rows, [float(s.get("duration", 4)) for s in rows], fps)
  except (TypeError, ValueError, OverflowError):
    return {}  # The structural validator reports invalid durations separately.


def pika_preflight_audio(project: dict, shot: dict, voice_mode: str,
                         production_kind: str | None = None, mv_relations: dict | None = None) -> dict:
  """Predict the supported pipeline's wiring for validation, not file availability.

  Rendering supplies its actual source. Legacy stand-alone lint callers without
  a pipeline hint keep the lyrics-based MV heuristic.
  """
  mv = production_kind == "mv" if production_kind is not None else has_song_vocals(project)
  voice = (not mv and voice_mode == "r2v" and bool(shot.get("narration"))
           and bool(project.get("tts_enabled", True)))
  relation = (mv_relations or {}).get(shot.get("shot_id"), "partially_copy") if mv else "partially_copy"
  return dict(audio_reference=mv or voice, audio_relation=relation,
              singing=mv and has_song_vocals(project), sync_visible=voice_mode == "r2v",
              soundtrack_only=mv)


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

  definitions = []
  if has_subject and has_identity_reference:
    definitions.append(
        f"<Subject 1> is the main character whose identity and appearance are "
        f"defined by <Picture 1>: {anchor.rstrip('.')}."
    )
    definitions.append(
        "<Picture 2> is the shot-planning reference for [Shot 1], showing its "
        "setting, props, viewpoint, and subject placement."
    )
  elif has_subject:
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
  if has_audio:
    if not narration:
      source = "the supplied audio for this shot; no words are specified"
    elif on_screen:
      source = "the recorded vocal for <Subject 1> (S1)"
    elif offscreen_singer:
      source = "the recorded vocal of the designated off-screen singer (S1)"
    elif singing:
      source = "the supplied soundtrack; its words are a timing cue, not an in-scene voice"
    else:
      source = "the supplied voiceover recording for the off-screen speaker (S1)"
    if not reuse:
      source = "a timbre reference only; its words, signal and timing are not reused"
    definitions.append(f"<Audio 1> is {source}.")

  task_prefix = "reference generation"
  if has_audio:
    task_prefix += " + audio reuse" if reuse else " + audio reference"
  summary = (
      f"[{task_prefix}] Generate a {max(0.0, float(duration)):.2f}-second video "
      + (
          "guided by <Picture 1> for <Subject 1>'s identity and <Picture 2> for "
          "the shot's setting and composition. The described performance unfolds "
          "naturally within this visual plan."
          if has_identity_reference else
          "guided by <Picture 1>. Preserve the referenced visual identity and scene "
          "while the described performance unfolds naturally."
      )
  )

  retention = []
  if has_subject and has_identity_reference:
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
  elif has_subject:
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
  if has_audio:
    relationship = {
        "fully_copy": "reuse this supplied shot clip as its entire soundtrack; add no other audio",
        "partially_copy": ("reuse the corresponding time window of the supplied soundtrack without additional layers"
                           if soundtrack_only else "retain this recording as one layer in the final mix"),
        "reference": "borrow vocal timbre only, not the source words, signal or timing",
    }[audio_relation]
    retention.append(f"<Audio 1>: {audio_relation} - {relationship}.")

  body = _timeline_body(normalize_camera_terms(motion_prompt)).strip()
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
          if has_identity_reference else
          "[Shot 1] Use <Picture 1> as the visual and shot-planning reference for "
          "the subject, scene, and composition as the performance develops."
      )
  )
  if composition:
    composition_ref = "<Picture 2>" if has_identity_reference else "<Picture 1>"
    detail.append(
        f"{composition_ref} establishes the subject placement, setting, and key props: "
        f"{composition.rstrip('.')}."
    )
  if has_subject:
    detail.append(
        (
            "Keep <Subject 1>'s face, hair, clothing, proportions, and distinctive "
            "features consistent with <Picture 1>, while pose, gaze, and expression "
            "change as required by the described performance."
            if has_identity_reference else
            "Keep <Subject 1>'s face, hair, clothing, proportions, and distinctive "
            "features consistent with the reference while pose, gaze, and expression "
            "change as required by the described performance."
        )
    )
  if has_audio and narration:
    line = f"<d>[Chinese] {narration}</d>"
    if not reuse:
      # Target words are supplied by the caller, not transcribed from the guide.
      if on_screen:
        verb = "sings" if singing else "speaks"
        detail.append(f"<Subject 1> (S1) {verb} the target line: {line} "
                      "The mouth follows that line naturally. The sample provides timbre only.")
      elif singing:
        detail.append(f"The sample supplies only vocal character, not the recorded performance. {closed}")
      else:
        detail.append(f"The narrator (S1) says in an off-screen voiceover: {line} {closed} "
                      "The voice sample supplies timbre only.")
    elif on_screen:
      verb = "sings" if singing else "speaks"
      tone = _emotion_clause(emotion)
      delivery = f" with {tone}" if tone else ""
      detail.append(f"<Subject 1> (S1) {verb}{delivery}: {line} "
                    "Match this person's mouth movements to the vocal syllables and pauses "
                    "in <Audio 1>. The lips settle when the line ends. "
                    "Anyone else in the frame listens with lips closed.")
    elif singing and not offscreen_singer:
      detail.append(f"The soundtrack <Audio 1> reaches the cue {line} "
                    f"The cue belongs to the recording alone. {closed}")
    elif offscreen_singer:
      detail.append(f"The designated off-screen singer (S1) sings: {line} {closed} "
                    "The vocal is heard from <Audio 1>.")
    else:
      detail.append(f"The narrator (S1) says in an off-screen voiceover: {line} {closed} "
                    "The spoken line is heard from <Audio 1>.")
  elif has_audio:
    cue = "Follow the supplied <Audio 1> for this interval." if reuse else "No target words are specified."
    detail.append(f"{cue} {closed}")
  elif narration:
    # Post-mixed comic VO is intentionally *not* uploaded to the video model.
    # Describe the visual constraint only: no audio label or instruction to voice new lines.
    detail.append(f"An off-screen voiceover is added in post-production. {closed}")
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
      + f"\n\noverall_soundscape: {sanitize_h3_soundscape(soundscape)}"
      + f"\n\nnon_diegetic_music: {music}"
  )
