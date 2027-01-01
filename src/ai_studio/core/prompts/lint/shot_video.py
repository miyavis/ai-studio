"""Check assembled video prompts against the selected backend and supplied references."""
from __future__ import annotations

from ai_studio.core.comfy.h3_grid import director_render_frames, snap_h3_frames, uses_director_h3_timing
from ai_studio.core.prompts.h3 import (
    _timeline_body,
    build_fl2va_prompt,
    build_i2va_prompt,
    build_pika_ref2va_prompt,
    build_r2va_prompt,
    first_frame_clause,
    normalize_camera_terms,
    pika_preflight_audio,
    resolve_voice_mode,
    tailframe_prompt,
)
from .diagnostics import _add
from .rules import H3_I2V_MIN_WORDS, H3_MIN_SEC, H3_REF2VA_MAX_WORDS, H3_REF2VA_MIN_WORDS
from .text import _h3_body_words, _words
import re


def check_h3_prompt(findings, ctx, item):
    shot_project = item.casting.prompt_project(ctx.raw)
    shot_motion = item.casting.motion_prompt(item.motion)
    # 模拟实际送入 H3 的完整提示词并检查厚度
    voice_mode, onscreen_spk, subject_visible = resolve_voice_mode(ctx.raw, item.raw, cast=item.casting)
    if item.casting.members is not None and item.raw.get("lip_sync") is True and (
        not item.narration or voice_mode != "r2v"
    ):
        _add(findings, "h3_lip_sync_cast_conflict", f"shots[{item.sid}].lip_sync",
             "lip_sync=true 要求当前镜头有台词且说话人属于画内 cast")
    fl2va = str(ctx.video_mode or "").lower() == "fl2va"
    pika_ref2va = str(ctx.video_mode or "").lower() == "pika_ref2va"
    pika_audio = pika_preflight_audio(ctx.raw, item.raw, voice_mode, ctx.production_kind, ctx.plans) if pika_ref2va else {}
    is_pika_audio_ref = bool(pika_audio.get("audio_reference"))
    is_r2v = (
        voice_mode == "r2v" and not fl2va and not pika_ref2va
        and str(ctx.video_mode or "").lower() != "i2va"
    )
    comp = first_frame_clause(item.keyframe)
    director = uses_director_h3_timing(ctx.raw)
    if fl2va:
        clip_duration = float(item.raw.get("duration") or H3_MIN_SEC)
        requested_frames = ctx.edit_frames.get(item.sid, round(clip_duration * ctx.fps))
        prompt_frames = (director_render_frames(requested_frames) if director
                         else snap_h3_frames(requested_frames))
        visual_only = ctx.production_kind == "mv" and ctx.raw.get("mv_frame_mode") == "fl2va"
        assembled_h3 = build_fl2va_prompt(
            shot_motion,
            prompt_frames / ctx.fps,
            ctx.soundscape,
            ctx.music_desc,
            style=ctx.style,
            subject=item.casting.subject if subject_visible else "",
            narration=item.narration,
            speaker=item.speaker,
            emotion=str(item.raw.get("emotion_en") or item.emotion),
            native_dialogue=voice_mode == "r2v" and subject_visible,
            visual_only=visual_only, opening_description=item.keyframe, ending_description=item.endframe,
        )
        if not item.keyframe.strip():
            _add(
                findings,
                "fl2va_first_frame_prompt_missing",
                f"shots[{item.sid}].keyframe_t2i_prompt",
                "缺少首帧画面描述",
            )
        if not (item.endframe if visual_only else tailframe_prompt(item.raw, ctx.raw)).strip():
            _add(
                findings,
                "fl2va_endpoint_prompt_missing",
                f"shots[{item.sid}].keyframe_end_t2i_prompt",
                "MV 首尾帧模式必须明确提供本镜尾帧描述" if visual_only else "既没有尾帧提示词，也无法从动作提示词推导终点",
            )
        transition = _timeline_body(normalize_camera_terms(item.motion))
        if (
            not transition.strip()
            or "Picture 1" not in assembled_h3
            or "Picture 2" not in assembled_h3
            or transition not in assembled_h3
        ):
            _add(
                findings,
                "fl2va_transition_missing",
                f"shots[{item.sid}].h3_motion_prompt",
                "缺少从首帧到尾帧的连续动作 / 运镜描述",
            )
    elif pika_ref2va:
        clip_duration = float(item.raw.get("duration") or H3_MIN_SEC)
        if director:
            edit_frames = ctx.edit_frames.get(item.sid, round(clip_duration * ctx.fps))
            clip_duration = director_render_frames(edit_frames) / ctx.fps
        assembled_h3 = build_pika_ref2va_prompt(
            shot_motion,
            shot_project,
            ctx.soundscape,
            ctx.music_desc,
            narration=item.narration,
            emotion=str(item.raw.get("emotion_en") or item.emotion),
            speaker=item.speaker,
            onscreen_speaker=onscreen_spk,
            subject_visible=subject_visible,
            composition=comp,
            duration=clip_duration,
            **pika_audio,
        )
        ref2va_sections = re.findall(
            r"(?m)^(subject_definitions|summary|retention_analysis|detailed_description|"
            r"overall_soundscape|non_diegetic_music):",
            assembled_h3,
        )
        required_ref2va_sections = [
            "subject_definitions", "summary", "retention_analysis",
            "detailed_description", "overall_soundscape", "non_diegetic_music",
        ]
        if ref2va_sections != required_ref2va_sections:
            _add(
                findings,
                "h3_ref2va_structure",
                f"shots[{item.sid}].h3_motion_prompt",
                f"Ref2VA 六段字段缺失、重复或顺序错误：{ref2va_sections}",
            )
    elif is_r2v:
        assembled_h3 = build_r2va_prompt(
            shot_motion,
            shot_project,
            ctx.soundscape,
            ctx.music_desc,
            narration=item.narration,
            emotion=str(item.raw.get("emotion_en") or item.emotion),
            speaker=item.speaker,
            onscreen_speaker=onscreen_spk,
            subject_visible=subject_visible,
            composition=comp,
        )
    else:
        assembled_h3 = build_i2va_prompt(
            shot_motion,
            ctx.soundscape,
            ctx.music_desc,
            style=ctx.style,
            subject=item.casting.subject if subject_visible else "",
            composition=comp,
        )
    floor = H3_REF2VA_MIN_WORDS if is_r2v or pika_ref2va else H3_I2V_MIN_WORDS
    h3_words = _h3_body_words(assembled_h3)
    if not fl2va and _words(item.motion) and h3_words < floor:
        _add(
            findings,
            "h3_thin_prompt",
            f"shots[{item.sid}].h3_motion_prompt",
            f"拼装后正文仅 {h3_words} 词，"
            f"{'Pika Ref2VA' if pika_ref2va else 'r2v' if is_r2v else 'i2v'} 镜建议 ≥{floor} 词",
        )
    elif not fl2va and (is_r2v or pika_ref2va) and h3_words > H3_REF2VA_MAX_WORDS:
        _add(
            findings,
            "h3_overlong_prompt",
            f"shots[{item.sid}].h3_motion_prompt",
            f"Ref2VA detailed_description 有 {h3_words} 词，超过通常建议的 {H3_REF2VA_MAX_WORDS} 词；"
            "删掉重复身份说明、模板微动作和无关环境变化。",
        )
    return is_r2v or fl2va or is_pika_audio_ref
