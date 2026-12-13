"""MiniMax H3 frame-grid helpers.

The official Director node rounds any requested frame count UP to the 17k+5
grid (5, 22, 39, ... 124 ... 362), and the model was trained on roughly
124-362 frames (5-15 s at 24 fps). Requesting an off-grid count therefore
renders more frames than asked for.
"""
from __future__ import annotations

H3_GRID_STEP = 17
H3_GRID_OFFSET = 5
H3_MIN_FRAMES = 5
H3_MAX_FRAMES = 362


def snap_h3_frames(frames: int) -> int:
  n = max(H3_MIN_FRAMES, int(frames))
  while n % H3_GRID_STEP != H3_GRID_OFFSET:
    n += 1
  return n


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
