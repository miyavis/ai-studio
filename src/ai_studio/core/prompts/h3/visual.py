"""Camera, style, shot framing and neutral scene conventions."""
from __future__ import annotations

from .casting import _DIALOGUE_BAN_RE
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


def _sanitize_h3_soundscape(text: str) -> str:
  """Strip negative dialogue/singing ban lists from soundscape (H3 runs at cfg 1)."""
  cleaned = _DIALOGUE_BAN_RE.sub("", text or "").strip()
  while cleaned.endswith(","):
    cleaned = cleaned[:-1].strip()
  return cleaned or DEFAULT_SOUNDSCAPE
