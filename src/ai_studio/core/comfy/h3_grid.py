"""MiniMax H3 frame-grid helpers.

The official Director node rounds any requested frame count UP to the 17k+5
grid (5, 22, 39, ... 124 ... 362), and the model was trained on roughly
124-362 frames (5-15 s at 24 fps). Requesting an off-grid count therefore
renders more frames than asked for.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

H3_GRID_STEP = 17
H3_GRID_OFFSET = 5
H3_MIN_FRAMES = 5
H3_MAX_FRAMES = 362
DIRECTOR_MIN_EDIT_SECONDS = 1.5
H3_MIN_GENERATION_FRAMES = 96  # 4 seconds at 24 fps, before grid alignment


def snap_h3_frames(frames: int) -> int:
  n = min(H3_MAX_FRAMES, max(H3_MIN_FRAMES, int(frames)))
  while n % H3_GRID_STEP != H3_GRID_OFFSET:
    n += 1
  return n


def director_render_frames(edit_frames: int) -> int:
  """Preserve the existing H3 generation minimum for shorter director cuts."""
  return snap_h3_frames(max(H3_MIN_GENERATION_FRAMES, edit_frames))


def uses_director_h3_timing(project: dict) -> bool:
  """Identify the opt-in director H3 workflows, excluding legacy callers."""
  production = project.get("production")
  if not isinstance(production, dict) or production.get("enabled") is not True:
    return False
  director = production.get("director")
  return (production.get("kind") in ("mv", "comic")
          and isinstance(director, dict)
          and type(director.get("schema_version")) is int and director["schema_version"] == 1
          and director.get("phase") in ("stills", "video")
          and director.get("video_workflow") in ("h3-director-i2v", "h3-director-fl2va", "pika-dialogue-take"))


def director_edit_frames(project: dict, fps: int) -> dict[int, int]:
  """Mirror cumulative production boundaries for prompt preflight."""
  if not uses_director_h3_timing(project):
    return {}
  cursor, previous, slots = Decimal(0), 0, {}
  try:
    for shot in sorted(project["shots"], key=lambda s: s["shot_id"]):
      cursor += Decimal(str(shot["duration"]))
      end = int((cursor * fps).to_integral_value(rounding=ROUND_HALF_UP))
      slots[shot["shot_id"]] = end - previous
      previous = end
  except (ArithmeticError, ValueError, TypeError, KeyError):
    return {}  # Structural validation handles incomplete authoring data.
  return slots


def snap_h3_frames_nearest(frames: int) -> int:
  """Grid value closest to `frames` (ties round up).

  Audio-driven shots need the clip length to match the voice slot: rounding up
  stretches the spoken line over a longer clip, so the lips drift away from the
  TTS track that is mixed in afterwards. The concat step freeze-pads the few
  missing frames.
  """
  target = max(H3_MIN_FRAMES, int(frames))
  up = snap_h3_frames(target)
  down = up - H3_GRID_STEP
  if down < H3_MIN_FRAMES:
    return up
  return down if (up - target) > (target - down) else up


def h3_frames_for_duration(seconds: float, fps: int) -> int:
  return min(H3_MAX_FRAMES, snap_h3_frames(round(float(seconds) * fps)))


def h3_frames_for_duration_nearest(seconds: float, fps: int) -> int:
  return min(H3_MAX_FRAMES, snap_h3_frames_nearest(round(float(seconds) * fps)))
