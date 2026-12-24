"""Resolve cast identities, visible speakers and dialogue direction."""
from __future__ import annotations

import re
from dataclasses import dataclass


SPEAKER_PROFILES = {
    "旁白": "a mature male narrator with a steady, low-pitched, story-telling voice",
    "男主": "a young man with a deep, restrained, commanding voice",
    "女主": "a young woman with a clear, bright, expressive voice",
    "反派": "an adult man with a low, cold, arrogant voice",
    "萝莉": "a young girl with a light, crisp, lively voice",
    "老者": "an elderly man with a hoarse, deep, weathered voice",
}
DEFAULT_SPEAKER_PROFILE = "an off-screen voice with a steady, natural delivery"


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_DIALOGUE_BAN_RE = re.compile(
    r",?\s*with\s+no\s+dialogue(?:\s*,\s*no\s+narration)?(?:\s*,?\s*and\s+no\s+singing)?"
    r"|,?\s*no\s+dialogue\b"
    r"|,?\s*no\s+narration\b"
    r"|,?\s*no\s+singing\b",
    re.IGNORECASE,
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
