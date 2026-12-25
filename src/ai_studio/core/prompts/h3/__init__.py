"""Public entry points for h3 prompt."""
from .casting import (
    ShotCast,
    has_song_vocals,
    infer_onscreen_speaker,
    resolve_shot_cast,
    resolve_voice_mode,
)
from .frames import build_fl2va_prompt, build_i2va_prompt
from .pika import build_pika_ref2va_prompt
from .pika_intent import (
    mv_mix_frames,
    pika_mv_audio_relations,
    pika_planned_relations,
    pika_preflight_audio,
)
from .reference import build_r2va_prompt
from .visual import (
    DEFAULT_MUSIC,
    DEFAULT_SOUNDSCAPE,
    _timeline_body,
    first_frame_clause,
    has_camera_motion,
    locked_off_phrases,
    normalize_camera_terms,
    tailframe_prompt,
)

__all__ = [
    "DEFAULT_MUSIC",
    "DEFAULT_SOUNDSCAPE",
    "ShotCast",
    "build_fl2va_prompt",
    "build_i2va_prompt",
    "build_pika_ref2va_prompt",
    "build_r2va_prompt",
    "first_frame_clause",
    "has_camera_motion",
    "has_song_vocals",
    "infer_onscreen_speaker",
    "locked_off_phrases",
    "mv_mix_frames",
    "normalize_camera_terms",
    "pika_mv_audio_relations",
    "pika_planned_relations",
    "pika_preflight_audio",
    "resolve_shot_cast",
    "resolve_voice_mode",
    "tailframe_prompt",
]
