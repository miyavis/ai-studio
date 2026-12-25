"""Check raw motion text, cast descriptions and still frame prompts."""
from __future__ import annotations

from .diagnostics import _add
from .rules import (
    BOOSTER_RE,
    CAMERA_MOVE_RE,
    ELLIPSIS_RE,
    H3_ABSTRACT_ADJECTIVE_RE,
    NEGATIVE_RE,
    NUMERIC_AGE_RE,
    RANGE_BRACKET_RE,
    RANGE_WORD_RE,
    RATIO_RE,
    T2I_MIN_WORDS,
    _TIMESTAMP_RE,
)
from .text import _has_ratio_token, _words
import re


def check_motion_text(findings, item):
    motion_beats = len(re.findall(r"\bthen\b", item.motion, re.I)) + 1
    camera_moves = len(CAMERA_MOVE_RE.findall(item.motion))
    if motion_beats >= 3 or camera_moves >= 2:
        _add(
            findings,
            "h3_motion_overloaded",
            f"shots[{item.sid}].h3_motion_prompt",
            f"检测到约 {motion_beats} 个动作节拍和 {camera_moves} 次运镜；建议检查是否有互不相关的动作，"
            "并把多次换向收敛成一条有明确构图目的的路径。",
        )

    if RANGE_BRACKET_RE.search(item.motion) or RANGE_WORD_RE.search(item.motion):
        _add(
            findings,
            "h3_range_notation",
            f"shots[{item.sid}].h3_motion_prompt",
            "出现区间式时间标注：官方只在真切镜处用 At 00:0X.000，一镜到底要改成 then 顺承的连续散文",
        )
    if "[Shot" in item.motion or _TIMESTAMP_RE.search(item.motion):
        _add(
            findings,
            "h3_shot_label_written_in",
            f"shots[{item.sid}].h3_motion_prompt",
            "手写了 [Shot N] 或 At 00:0X.000：脚本会自动补 [Shot 1]，单条素材里的切镜时间戳属误用",
        )
    neg = NEGATIVE_RE.findall(item.motion)
    if neg:
        _add(
            findings,
            "h3_negative_directive",
            f"shots[{item.sid}].h3_motion_prompt",
            f"写了否定/禁列短语 {sorted(set(n.strip() for n in neg if n.strip()))}，H3 无负面分支会反向引入",
        )
    if _has_ratio_token(item.motion, strip_timestamps=True):
        _add(
            findings,
            "h3_canvas_ratio_written_in",
            f"shots[{item.sid}].h3_motion_prompt",
            "H3 提示词里写了画幅比例/分辨率",
        )
    abstract_hits = H3_ABSTRACT_ADJECTIVE_RE.findall(item.motion)
    if abstract_hits:
        _add(
            findings,
            "h3_abstract_adjectives",
            f"shots[{item.sid}].h3_motion_prompt",
            f"命中抽象画质词 {sorted(set(a.lower() for a in abstract_hits))}，易削弱物理动作表现",
        )
    if ELLIPSIS_RE.search(item.narration):
        _add(findings, "tts_ellipsis_in_line", f"shots[{item.sid}].narration", "台词含省略号")


def check_keyframes(findings, ctx, item):
    if RATIO_RE.search(item.keyframe):
        _add(
            findings,
            "t2i_ratio_or_resolution",
            f"shots[{item.sid}].keyframe_t2i_prompt",
            f"命中 {RATIO_RE.findall(item.keyframe)[:3]}，比例交给 latent 尺寸",
        )
    boost = BOOSTER_RE.findall(item.keyframe)
    if boost:
        _add(
            findings,
            "t2i_quality_booster",
            f"shots[{item.sid}].keyframe_t2i_prompt",
            f"命中画质堆叠词 {sorted(set(b.lower() for b in boost))}",
        )
    age = NUMERIC_AGE_RE.findall(item.keyframe)
    if age:
        _add(
            findings,
            "t2i_numeric_age",
            f"shots[{item.sid}].keyframe_t2i_prompt",
            f"出现数字年龄 {age}，官方要求写人生阶段",
        )
    if str(ctx.video_mode or "").lower() == "fl2va" and item.endframe:
        if RATIO_RE.search(item.endframe):
            _add(
                findings,
                "t2i_ratio_or_resolution",
                f"shots[{item.sid}].keyframe_end_t2i_prompt",
                f"命中 {RATIO_RE.findall(item.endframe)[:3]}，比例交给 latent 尺寸",
            )
        end_boost = BOOSTER_RE.findall(item.endframe)
        if end_boost:
            _add(
                findings,
                "t2i_quality_booster",
                f"shots[{item.sid}].keyframe_end_t2i_prompt",
                f"命中画质堆叠词 {sorted(set(b.lower() for b in end_boost))}",
            )
        end_age = NUMERIC_AGE_RE.findall(item.endframe)
        if end_age:
            _add(
                findings,
                "t2i_numeric_age",
                f"shots[{item.sid}].keyframe_end_t2i_prompt",
                f"出现数字年龄 {end_age}，官方要求写人生阶段",
            )

    # 评估拼接 style + anchor 后的 T2I 完整厚度
    t2i_parts = [item.keyframe]
    if item.casting.members is not None:
        t2i_parts.append(item.casting.frame_clause())
        for description in item.casting.members:
            if NUMERIC_AGE_RE.search(description):
                _add(findings, "t2i_numeric_age", f"shots[{item.sid}].cast",
                     "角色资产描述中出现数字年龄，改用人生阶段")
            if NEGATIVE_RE.search(description):
                _add(findings, "h3_negative_directive", f"shots[{item.sid}].cast",
                     "角色资产描述包含否定词，拼入 H3 会反向引入")
    elif ctx.anchor and item.casting.visible:
        t2i_parts.append(ctx.anchor)
    if ctx.style:
        t2i_parts.append(ctx.style)
    full_t2i_words = _words(", ".join(p for p in t2i_parts if p))
    if _words(item.keyframe) and full_t2i_words < T2I_MIN_WORDS:
        _add(
            findings,
            "t2i_thin_prompt",
            f"shots[{item.sid}].keyframe_t2i_prompt",
            f"拼接后仅 {full_t2i_words} 词（单镜 {_words(item.keyframe)} 词），官方模板约 400-500 词",
        )
