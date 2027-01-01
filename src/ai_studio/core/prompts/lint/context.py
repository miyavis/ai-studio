"""Immutable inputs shared by the independent shot checks."""
from __future__ import annotations

from dataclasses import dataclass
from ai_studio.core.comfy.h3_grid import director_edit_frames
from ai_studio.core.prompts.h3 import (DEFAULT_MUSIC, DEFAULT_SOUNDSCAPE, ShotCast, pika_planned_relations,
                         resolve_shot_cast)
from .text import song_timed_lines


@dataclass(frozen=True)
class ProjectContext:
    raw: dict
    style: str
    negative: str
    anchor: str
    soundscape: str
    music_desc: str
    plans: dict
    edit_frames: dict
    measured: dict
    sung_lines: set[str]
    fps: int
    video_mode: str | None
    production_kind: str | None
    voice_presets: dict | None
    language: str

    @classmethod
    def from_project(cls, project, *, fps, video_mode, production_kind, voice_durations,
                     voice_presets, language):
        return cls(
            raw=project,
            edit_frames=director_edit_frames(project, fps),
            style=str(project.get("style_suffix") or ""),
            negative=str(project.get("negative_prompt") or ""),
            anchor=str(project.get("character_anchor") or ""),
            soundscape=str(project.get("h3_soundscape") or DEFAULT_SOUNDSCAPE),
            music_desc=str(project.get("h3_music") or DEFAULT_MUSIC),
            plans=pika_planned_relations(project, production_kind, fps) if video_mode == "pika_ref2va" else {},
            measured=voice_durations or {}, sung_lines=song_timed_lines(project),
            fps=fps, video_mode=video_mode, production_kind=production_kind,
            voice_presets=voice_presets, language=language,
        )


@dataclass(frozen=True)
class ShotContext:
    raw: dict
    sid: object
    motion: str
    keyframe: str
    endframe: str
    narration: str
    emotion: str
    speaker: str
    casting: ShotCast

    @classmethod
    def from_shot(cls, project, shot):
        return cls(
            raw=shot, sid=shot.get("shot_id"),
            motion=str(shot.get("h3_motion_prompt") or ""),
            keyframe=str(shot.get("keyframe_t2i_prompt") or ""),
            endframe=str(shot.get("keyframe_end_t2i_prompt") or ""),
            narration=str(shot.get("narration") or "").strip(),
            emotion=str(shot.get("emotion") or "") or str(shot.get("instruct") or ""),
            speaker=str(shot.get("speaker") or "").strip(),
            casting=resolve_shot_cast(project, shot),
        )
