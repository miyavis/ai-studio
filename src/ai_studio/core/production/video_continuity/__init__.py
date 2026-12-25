"""Read-only, sampled video continuity signals; never a visual quality verdict."""
from __future__ import annotations

from statistics import fmean
import subprocess

from .analysis import CAMERAS, HEIGHT, WIDTH, difference, flag, measure_samples
from .media import decode_samples as _decode_samples, decode_tail as _decode_tail
from .media import ensure_unchanged, metadata, pinned

_ERRORS = (OSError, ValueError, TypeError, OverflowError, subprocess.TimeoutExpired)


def inspect_video_continuity(project_dir, candidate, *, camera_intent=None, previous=None,
                             expect_static=False, expected_cut=False):
    """Inspect a hash-bound existing candidate, with an authorized adjacent previous candidate.

    The caller authenticates the approved plan/receipt and determines adjacency and group.
    expected_cut suppresses interpretation flags at the seam, not visual measurements.
    """
    base = {"schema_version": 1, "scope": "sampled-luma-timing-and-motion-proxies",
            "status": "needs_review", "automatic": False, "identity_verified": False}
    try:
        if (camera_intent is not None and (not isinstance(camera_intent, str) or camera_intent not in CAMERAS)
                or type(expect_static) is not bool or type(expected_cut) is not bool):
            raise ValueError("无效的运镜、静止或剪辑意图")
        path, pin, version = pinned(project_dir, candidate)
        info = metadata(path)
        samples = _decode_samples(path, info)
        measured = measure_samples(samples, camera_intent=camera_intent, expect_static=expect_static)
        ensure_unchanged(project_dir, pin, version)
        times = [t for t, _ in samples]
        result = dict(base, candidate=pin, camera_intent=camera_intent, expect_static=expect_static,
                      sampling={"source_fps": info["fps"], "source_duration_seconds": info["duration"],
                                "sample_count": len(times), "timestamps_seconds": [round(t, 6) for t in times],
                                "maximum_sampling_gap_seconds": round(max(b - a for a, b in zip(times, times[1:])), 6)
                                if len(times) > 1 else None,
                                "sample_grid": [WIDTH, HEIGHT], "basis": "decoded frame PTS relative to visual input"},
                      limitations=["样本只能标记疑点，略过的帧可能含缺陷；无检查项不等于通过。",
                                   "统一缩放灰度图不评估人物身份、动作语义、口型或真实相机位姿。"],
                      **measured)
    except _ERRORS as exc:
        return dict(base, status="blocked", blocked_reasons=[str(exc)])
    if previous is not None:
        try:
            if not samples or samples[0][0] > .25:
                raise ValueError("没有可信的当前镜开头样本")
            prev_path, prior_pin, prior_version = pinned(project_dir, previous)
            prior_info = metadata(prev_path)
            previous_t, previous_frame = _decode_tail(prev_path, prior_info)
            ensure_unchanged(project_dir, prior_pin, prior_version)
            time, frame = samples[0]
            luma = abs(fmean(previous_frame) - fmean(frame)) / 255
            aspect = ((info["width"] / info["height"]) / (prior_info["width"] / prior_info["height"]))
            delta = round(difference(previous_frame, frame), 6) if abs(aspect - 1) <= .02 else None
            result["transition"] = {"status": "needs_review", "previous": prior_pin,
                                    "basis": "sampled_tail_to_start", "previous_time_seconds": round(previous_t, 6),
                                    "current_time_seconds": round(time, 6), "expected_cut": expected_cut,
                                    "luma_delta_normalized": round(luma, 6), "frame_mae_normalized": delta}
            if not expected_cut and luma >= .2:
                result["findings"].append(flag("cross_shot_lighting_proxy", time, time,
                                               "相邻审批镜头尾到首的亮度差较大；核对作者的光线和切点意图。"))
        except _ERRORS as exc:
            result["transition"] = {"status": "blocked", "blocked_reasons": [str(exc)]}
        try:
            ensure_unchanged(project_dir, pin, version)
        except _ERRORS as exc:
            return dict(base, status="blocked", blocked_reasons=[str(exc)])
    return result
