"""Validate node parameters before a workflow is submitted."""
from __future__ import annotations

from .diagnostics import Finding, _add
from .rules import (
    ACE_CAPTION_MAX_CHARS,
    NEGATIVE_RE,
    REF2VA_MAX_AUDIOS,
    REF2VA_MAX_FILES,
    REF2VA_MAX_IMAGES,
    REF2VA_MAX_VIDEOS,
)
from .text import _has_ratio_token
from typing import Any


def lint_workflow(
    workflow: dict,
    kind: str,
    *,
    negative_prompt: str = "",
    prev_canvas: tuple[int, int] | None = None,
    bgm_seed: Any = ...,
) -> list[Finding]:
    """按工作流节点参数校验采样步数、cfg、画布、调度与 seed。"""
    findings: list[Finding] = []
    if not isinstance(workflow, dict):
        return findings

    if "nodes" in workflow and isinstance(workflow["nodes"], list):
        _add(
            findings,
            "workflow_format_unsupported",
            f"workflow({kind})",
            "检测到网页 UI 格式工作流，请导出为 API 格式（Save API Format）以启用节点拦截",
        )
        return findings

    nodes = [n.get("inputs") or {} for n in workflow.values() if isinstance(n, dict)]

    if kind == "t2i":
        for node in nodes:
            if "steps" in node and "cfg" in node:
                steps = float(node["steps"])
                cfg = float(node["cfg"])
                if steps < 30:
                    _add(findings, "t2i_steps_low", "KSampler", f"steps={steps:g} 低于官方 40-50 步区间")
                if cfg <= 1.0 and (negative_prompt or "").strip():
                    _add(
                        findings,
                        "t2i_negative_ignored",
                        "KSampler",
                        f"cfg={cfg:g} 时 ComfyUI 跳过 negative 分支，负面词不生效",
                    )

    if kind == "h3":
        for node in nodes:
            width = node.get("width")
            height = node.get("height")
            if width and height:
                if int(width) % 32 or int(height) % 32:
                    _add(
                        findings,
                        "h3_canvas_not_multiple_of_32",
                        "MiniMaxH3Director",
                        f"{width}×{height} 不是 32 的倍数",
                    )
                if prev_canvas and (int(width), int(height)) != tuple(prev_canvas):
                    _add(
                        findings,
                        "h3_canvas_changed",
                        "MiniMaxH3Director",
                        f"画布由 {prev_canvas[0]}×{prev_canvas[1]} 改为 {width}×{height}，同 seed 台词与服从度不可比",
                    )
            for field in ("global_prompt", "prompt"):
                text = str(node.get(field) or "")
                if not text:
                    continue
                neg = NEGATIVE_RE.findall(text)
                if neg:
                    _add(
                        findings,
                        "h3_negative_directive",
                        f"MiniMaxH3Director.{field}",
                        f"写了否定/禁列短语 {sorted(set(n.strip() for n in neg if n.strip()))}",
                    )
                if _has_ratio_token(text, strip_timestamps=True):
                    _add(
                        findings,
                        "h3_canvas_ratio_written_in",
                        f"MiniMaxH3Director.{field}",
                        "global_prompt 写了画幅比例",
                    )
            total_refs = 0
            has_ref = False
            for field in ("images", "videos", "audios"):
                limit = {"images": REF2VA_MAX_IMAGES, "videos": REF2VA_MAX_VIDEOS, "audios": REF2VA_MAX_AUDIOS}[field]
                value = node.get(field)
                if isinstance(value, (list, tuple)):
                    has_ref = True
                    total_refs += len(value)
                    if len(value) > limit:
                        _add(
                            findings,
                            "h3_ref_limit_exceeded",
                            f"MiniMaxH3Director.{field}",
                            f"{field} 传了 {len(value)} 项，上限 {limit}",
                        )
            if has_ref and total_refs > REF2VA_MAX_FILES:
                _add(
                    findings,
                    "h3_ref_limit_exceeded",
                    "MiniMaxH3Director.refs",
                    f"参考文件总数 {total_refs} 项，超出总上限 {REF2VA_MAX_FILES}",
                )
        for node in nodes:
            if "max_raw_t" in node:
                if float(node.get("max_raw_t", 1.0)) != 1.0 or float(node.get("final_step_size_scale", 0.5)) != 0.5:
                    _add(
                        findings,
                        "h3_scheduler_off_official",
                        "pi-Flow Scheduler",
                        f"max_raw_t={node.get('max_raw_t')}、final_step_size_scale={node.get('final_step_size_scale')}，"
                        "pi-H3 1.5 官方两项都用 1.0 / 0.5",
                    )

    if kind == "acestep":
        for node in nodes:
            if "language" not in node and "lyrics" not in node:
                continue
            lyrics = str(node.get("lyrics") or "")
            instrumental = lyrics.strip().lower() == "[instrumental]"
            if instrumental and str(node.get("language") or "").strip() not in ("", "unknown"):
                _add(
                    findings,
                    "ace_language_set_for_instrumental",
                    "TextEncodeAceStepAudio1.5",
                    f"纯器乐轨 language={node.get('language')}，官方语义应留 unknown",
                )
            if len(str(node.get("tags") or "")) > ACE_CAPTION_MAX_CHARS:
                _add(
                    findings,
                    "ace_caption_too_long",
                    "TextEncodeAceStepAudio1.5.tags",
                    f"{len(str(node.get('tags')))} 字符超过上限 {ACE_CAPTION_MAX_CHARS}",
                )
            if not isinstance(bgm_seed, int):
                _add(
                    findings,
                    "ace_seed_randomized",
                    "TextEncodeAceStepAudio1.5",
                    "调用方未提供固定 seed（run_acestep 当前每轮随机），BGM 跨阶段不可复现",
                )
    return findings
