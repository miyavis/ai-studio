"""Lightweight validation for project.json files; no third-party dependency."""
from __future__ import annotations

import math
from typing import Any


def validate_project(project: Any, source: str = "project.json") -> dict:
  """Validate the common project/shot structure and return the original mapping.

  Validation is intentionally permissive about optional fields so older project
  files continue to work, while rejecting malformed structures before rendering.
  """
  if not isinstance(project, dict):
    raise ValueError(f"{source}: 根节点必须是 JSON 对象")
  shots = project.get("shots")
  if not isinstance(shots, list) or not shots:
    raise ValueError(f"{source}: shots 必须是非空数组")

  seen = set()
  for index, shot in enumerate(shots):
    label = f"{source}: shots[{index}]"
    if not isinstance(shot, dict):
      raise ValueError(f"{label} 必须是对象")
    sid = shot.get("shot_id")
    if isinstance(sid, bool) or not isinstance(sid, int) or sid < 1:
      raise ValueError(f"{label}.shot_id 必须是正整数")
    if sid in seen:
      raise ValueError(f"{label}.shot_id={sid} 重复")
    seen.add(sid)
    if "duration" in shot:
      try:
        duration = float(shot["duration"])
      except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}.duration 必须是正数") from exc
      if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"{label}.duration 必须是有限的正数")

  if "music" in project and not isinstance(project["music"], dict):
    raise ValueError(f"{source}: music 必须是对象")
  return project
