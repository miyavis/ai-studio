"""Check shot timing, frame alignment and existing dialogue durations."""
from __future__ import annotations

from ai_studio.core.comfy.h3_grid import (DIRECTOR_MIN_EDIT_SECONDS, director_render_frames,
                                        snap_h3_frames, snap_h3_frames_nearest, uses_director_h3_timing)
from .diagnostics import _add
from .rules import H3_MAX_SEC, H3_MIN_SEC, LINE_TAIL_TOLERANCE_SEC, SLOW_RATE_RE
from .text import _estimate_speech_seconds, normalize_speaker_label, speaker_native_language


def check_timing(findings, ctx, item, ceil_timing):
    if "duration" in item.raw and item.raw["duration"] is not None:
        dur = float(item.raw["duration"])
        director = uses_director_h3_timing(ctx.raw)
        minimum = DIRECTOR_MIN_EDIT_SECONDS if director else H3_MIN_SEC
        if dur < minimum or dur > H3_MAX_SEC:
            _add(
                findings,
                "h3_duration_out_of_range",
                f"shots[{item.sid}].duration",
                (f"{dur:.2f}s 超出导演剪辑时槽 {minimum:g}-{H3_MAX_SEC:g}s" if director else
                 f"{dur:.2f}s 超出官方 {H3_MIN_SEC:.0f}-{H3_MAX_SEC:.0f}s"),
            )
        requested = ctx.edit_frames.get(item.sid, round(dur * ctx.fps))
        if director:
            snapped = director_render_frames(requested)
        elif ceil_timing:
            snapped = snap_h3_frames(requested)  # 画内原生对白与 FL2VA 使用向上吸附
        else:
            snapped = snap_h3_frames_nearest(requested)
        if (ceil_timing) and snapped < requested:
            _add(
                findings,
                "h3_frame_snap",
                f"shots[{item.sid}].duration",
                f"请求 {requested} 帧吸附到 {snapped} 帧，差 {requested - snapped} 帧（画内对白 / FL2VA 不可向下吸附）",
            )
        if item.narration and (item.narration not in ctx.sung_lines or (isinstance(item.sid, int) and ctx.measured.get(item.sid))):
            is_slow = bool(SLOW_RATE_RE.search(item.emotion))
            est_sec, desc = _estimate_speech_seconds(item.narration, slow=is_slow)
            actual_dur = ctx.measured.get(item.sid) if isinstance(item.sid, int) else None
            effective_speech = actual_dur if actual_dur else est_sec

            if is_slow and dur < effective_speech:
                _add(
                    findings,
                    "tts_rate_conflicts_with_duration",
                    f"shots[{item.sid}].emotion",
                    f"instruct 含慢语速，{desc}需约 {effective_speech:.1f}s，镜长只有 {dur:.1f}s",
                )
            elif dur < effective_speech + LINE_TAIL_TOLERANCE_SEC:
                basis_tag = "实测配音" if actual_dur else f"{desc}估算"
                _add(
                    findings,
                    "tts_line_overruns_shot",
                    f"shots[{item.sid}].duration",
                    f"台词（{basis_tag} {effective_speech:.1f}s）装不进 {dur:.1f}s 镜长",
                )
        if item.narration:
            presets = ctx.voice_presets or {}
            preset = str(
                presets.get(item.speaker)
                or presets.get(normalize_speaker_label(item.speaker))
                or ""
            ).strip()
            native = speaker_native_language(preset)
            if native and ctx.language and not native.lower().startswith(ctx.language.strip().lower()):
                _add(
                    findings,
                    "tts_speaker_language_mismatch",
                    f"shots[{item.sid}].speaker",
                    f"{preset} 母语是 {native}，台词语言是 {ctx.language}",
                )
