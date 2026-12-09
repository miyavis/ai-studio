"""Lightweight validation for project.json files; no third-party dependency."""
from __future__ import annotations

import math
from typing import Any


def _positive_number(value: Any, label: str) -> float:
  if isinstance(value, bool):
    raise ValueError(f"{label} 必须是有限的正数")
  try:
    number = float(value)
  except (TypeError, ValueError) as exc:
    raise ValueError(f"{label} 必须是有限的正数") from exc
  if not math.isfinite(number) or number <= 0:
    raise ValueError(f"{label} 必须是有限的正数")
  return number


def validate_project(project: Any, source: str = "project.json") -> dict:
  """Validate the common project/shot structure and return the original mapping.

  Validation is intentionally permissive about optional fields so older project
  files continue to work, while rejecting malformed structures and broken MV
  alignment rules before rendering.
  """
  if not isinstance(project, dict):
    raise ValueError(f"{source}: 根节点必须是 JSON 对象")
  shots = project.get("shots")
  if not isinstance(shots, list) or not shots:
    raise ValueError(f"{source}: shots 必须是非空数组")

  seen = set()
  durations = []
  narrated = 0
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
      durations.append(_positive_number(shot["duration"], f"{label}.duration"))

    motion = shot.get("h3_motion_prompt")
    if not isinstance(motion, str) or not motion.strip():
      raise ValueError(f"{label}.h3_motion_prompt 必须是非空字符串")

    if str(shot.get("narration") or "").strip():
      narrated += 1

  if "music" in project:
    music = project["music"]
    if not isinstance(music, dict):
      raise ValueError(f"{source}: music 必须是对象")

    music_duration = None
    if "duration" in music:
      music_duration = _positive_number(music["duration"], f"{source}: music.duration")

    for key in ("intro_target", "outro_target"):
      if key in music:
        _positive_number(music[key], f"{source}: music.{key}")

    lyrics = music.get("lyrics") or ""
    lyric_lines = []
    if isinstance(lyrics, str):
      lyric_lines = [
          line.strip() for line in lyrics.splitlines()
          if line.strip() and not line.strip().startswith(("[", "("))
      ]

    # MV 铁律（docs/SKILL.md:163）：带词镜头一一对应歌词行，镜头时长总和等于
    # music.duration。漫剧 music.lyrics 通常为 "[Instrumental]"，无歌词行时跳过。
    if lyric_lines:
      if narrated != len(lyric_lines):
        raise ValueError(
            f"{source}: 带词 narration 条数 {narrated} 与歌词行数 {len(lyric_lines)} 不一致"
        )
      if music_duration is not None and len(durations) == len(shots):
        shot_total = sum(durations)
        if abs(shot_total - music_duration) > 0.01:
          raise ValueError(
              f"{source}: shots 时长总和 {shot_total:.2f}s 与 music.duration "
              f"{music_duration:.2f}s 不一致"
          )
  if "h3_ambience_gain_db" in project:
    raw_gain = project["h3_ambience_gain_db"]
    if isinstance(raw_gain, bool):
      raise ValueError(f"{source}: h3_ambience_gain_db 必须是数字（dB），不能是布尔值")
    try:
      gain = float(raw_gain)
    except (TypeError, ValueError) as exc:
      raise ValueError(f"{source}: h3_ambience_gain_db 必须是数字（dB）") from exc
    if not math.isfinite(gain):
      raise ValueError(f"{source}: h3_ambience_gain_db 必须是有限数字（dB）")
  return project
