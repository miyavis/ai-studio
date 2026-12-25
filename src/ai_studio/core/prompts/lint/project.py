"""Coordinate the project checks in report order."""
from __future__ import annotations

from .context import ProjectContext, ShotContext

from .diagnostics import Finding, _add
from .rules import (
    ACE_CAPTION_MAX_CHARS,
    BOOSTER_RE,
    H3_FPS,
    INSTRUMENTAL_BAN_TAG_RE,
    NEGATIVE_RE,
    NUMERIC_AGE_RE,
    RATIO_RE,
)
from .shot_timing import check_timing
from .shot_video import check_h3_prompt
from .shot_visual import check_keyframes, check_motion_text
from .text import _negative_conflicts
from typing import Any


def _check_style(findings, shots, ctx):
    conflicts = _negative_conflicts(ctx.style, ctx.negative)
    if conflicts:
        _add(
            findings,
            "t2i_style_negative_conflict",
            "style_suffix/negative_prompt",
            f"style_suffix 与 negative_prompt 同时出现 {conflicts}，两边互相否定",
        )
    if RATIO_RE.search(ctx.style):
        _add(
            findings,
            "t2i_ratio_or_resolution",
            "style_suffix",
            f"全局后缀命中 {RATIO_RE.findall(ctx.style)[:3]}，拼入任意首帧均违规",
        )
    style_boost = BOOSTER_RE.findall(ctx.style)
    if style_boost:
        _add(
            findings,
            "t2i_quality_booster",
            "style_suffix",
            f"全局后缀命中画质堆叠词 {sorted(set(b.lower() for b in style_boost))}",
        )
    if ctx.anchor and (not shots or any("cast" not in shot for shot in shots)):
        neg_anchor = NEGATIVE_RE.findall(ctx.anchor)
        if neg_anchor:
            _add(
                findings,
                "h3_negative_directive",
                "character_anchor",
                f"角色锚点含否定词 {sorted(set(n.strip() for n in neg_anchor if n.strip()))}，拼入 H3 会反向引入",
            )
        age_anchor = NUMERIC_AGE_RE.findall(ctx.anchor)
        if age_anchor:
            _add(
                findings,
                "t2i_numeric_age",
                "character_anchor",
                f"角色锚点出现数字年龄 {age_anchor}，官方要求写人生阶段",
            )
    if ctx.soundscape:
        neg_sound = NEGATIVE_RE.findall(ctx.soundscape)
        if neg_sound:
            _add(
                findings,
                "h3_negative_directive",
                "h3_soundscape",
                f"全局音景含否定词 {sorted(set(n.strip() for n in neg_sound if n.strip()))}，H3 无负面分支会反向引入",
            )


def _check_music(findings, project, bgm_seed_source):
    # 3. 音乐配置校验
    music = project.get("music") or {}
    if isinstance(music, dict):
        tags = str(music.get("tags") or "")
        tags_extra = str(music.get("tags_extra") or "")
        combined_tags = f"{tags}, {tags_extra}".strip(", ") if tags_extra else tags
        lyrics = str(music.get("lyrics") or "")
        if len(combined_tags) > ACE_CAPTION_MAX_CHARS:
            _add(
                findings,
                "ace_caption_too_long",
                "music.tags",
                f"拼接 tags_extra 后共 {len(combined_tags)} 字符，超过上限 {ACE_CAPTION_MAX_CHARS}",
            )
        instrumental = lyrics.strip().lower() == "[instrumental]"
        if instrumental and INSTRUMENTAL_BAN_TAG_RE.search(combined_tags):
            _add(
                findings,
                "ace_instrumental_negative_tags",
                "music.tags",
                "器乐轨已由 lyrics=[Instrumental] 决定，tags/tags_extra 再堆 no vocals/instrumental 属互斥描述",
            )
        declared_seed = music.get("seed") if bgm_seed_source is ... else bgm_seed_source
        if instrumental and not isinstance(declared_seed, int):
            _add(findings, "ace_seed_randomized", "music", "未固定 BGM seed（music.seed），重跑会换曲")


def lint_project(
    project: dict,
    *,
    voice_presets: dict[str, str] | None = None,
    language: str = "Chinese",
    fps: int = H3_FPS,
    bgm_seed_source: Any = ...,
    voice_durations: dict[int, float] | None = None,
    video_mode: str | None = None,
    production_kind: str | None = None,
) -> list[Finding]:
    """按 project.json 校验拼装前与拼装后的首帧 / H3 / TTS / ACE-Step 四类提示词与参数。"""
    findings: list[Finding] = []
    shots = [s for s in (project.get("shots") or []) if isinstance(s, dict)]
    ctx = ProjectContext.from_project(
        project, fps=fps, video_mode=video_mode, production_kind=production_kind,
        voice_durations=voice_durations, voice_presets=voice_presets, language=language,
    )
    _check_style(findings, shots, ctx)
    for shot in shots:
        item = ShotContext.from_shot(project, shot)
        check_motion_text(findings, item)
        check_keyframes(findings, ctx, item)
        ceil_timing = check_h3_prompt(findings, ctx, item)
        check_timing(findings, ctx, item, ceil_timing)
    _check_music(findings, project, bgm_seed_source)
    return findings
