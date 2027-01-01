"""Determine the relation of an existing clip to the shot interval."""
from __future__ import annotations

from ai_studio.core.comfy.h3_grid import director_edit_frames, director_render_frames, h3_frames_for_duration
from .casting import has_song_vocals
from math import isclose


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
    durations = [float(s.get("duration", 4)) for s in rows]
    slots = director_edit_frames(project, fps)
    if slots:
      return {sid: "fully_copy" if frames == director_render_frames(frames) else "partially_copy"
              for sid, frames in slots.items()}
    return pika_mv_audio_relations(rows, durations, fps)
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
