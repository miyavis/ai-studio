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


def h3_frames_for_duration(seconds: float, fps: int) -> int:
  return min(H3_MAX_FRAMES, snap_h3_frames(round(float(seconds) * fps)))
