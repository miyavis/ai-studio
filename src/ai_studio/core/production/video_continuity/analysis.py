from __future__ import annotations

import math
from statistics import fmean, median

from ai_studio.core.director.camera import MOVEMENTS as CAMERAS

WIDTH, HEIGHT = 64, 36
PIXELS = WIDTH * HEIGHT
MAX_SAMPLES = 73
_THRESHOLDS = {"near_repeat_mae": 0.005, "repeat_run_seconds": 0.67, "alternating_luma_delta": 0.08,
               "abrupt_change_mae": 0.20, "neighbor_mae": 0.08, "locked_shift_diagonal_fraction": 0.025}


def difference(a, b):
    return fmean(abs(x - y) for x, y in zip(a, b)) / 255


def _global_motion(samples):
    # Optional; phase correlation estimates dominant translation, not camera pose.
    if len(samples) < 2:
        return []
    try:
        import cv2
        import numpy as np
    except (ImportError, OSError):
        return [None] * max(0, len(samples) - 1)
    window = cv2.createHanningWindow((WIDTH, HEIGHT), cv2.CV_32F)
    frames = [np.frombuffer(frame, dtype=np.uint8).reshape(HEIGHT, WIDTH).astype(np.float32)
              for _, frame in samples]
    out = []
    diagonal = math.hypot(WIDTH, HEIGHT)
    for a, b in zip(frames, frames[1:]):
        shift = None
        if float(a.std()) >= 6 and float(b.std()) >= 6:
            try:
                (x, y), response = cv2.phaseCorrelate(a - a.mean(), b - b.mean(), window)
                value = math.hypot(x, y) / diagonal
                if math.isfinite(value) and math.isfinite(response) and response >= .35 and value <= .25:
                    shift = value
            except cv2.error:
                pass
        out.append(shift)
    return out


def flag(code, start, end, detail):
    return {"code": code, "status": "needs_review", "start_seconds": round(start, 6),
            "end_seconds": round(end, 6), "detail": detail}


def measure_samples(samples, *, camera_intent=None, expect_static=False):
    """Measure sparse grayscale evidence. Absence of a flag isn't acceptance."""
    if (camera_intent is not None and (not isinstance(camera_intent, str) or camera_intent not in CAMERAS)
            or type(expect_static) is not bool):
        raise ValueError("无效的镜头运动或静止意图")
    if not isinstance(samples, (list, tuple)) or len(samples) > MAX_SAMPLES:
        raise ValueError("超出时间采样限制")
    times, frames = [], []
    for t, frame in samples:
        if (type(t) not in (int, float) or not math.isfinite(t) or t < 0 or (times and t <= times[-1])
                or not isinstance(frame, bytes) or len(frame) != PIXELS):
            raise ValueError("样本时间戳必须递增且画面满足固定灰度尺寸")
        times.append(t)
        frames.append(frame)
    gaps = [b - a for a, b in zip(times, times[1:])]
    diffs = [difference(a, b) for a, b in zip(frames, frames[1:])]
    lumas = [fmean(frame) / 255 for frame in frames]
    jumps = [b - a for a, b in zip(lumas, lumas[1:])]
    findings = []
    if len(samples) < 4:
        findings.append(flag("insufficient_samples", times[0] if times else 0,
                             times[-1] if times else 0, "有效画面样本不足，不能判断时间连续性。"))

    run = None
    best = (0.0, 0, 0)
    for idx, (delta, gap) in enumerate(zip(diffs, gaps)):
        if delta <= _THRESHOLDS["near_repeat_mae"] and gap <= .35:
            run = idx if run is None else run
            length = times[idx + 1] - times[run]
            if length > best[0]:
                best = (length, run, idx + 1)
        else:
            run = None
    if not expect_static and best[0] + 1e-6 >= _THRESHOLDS["repeat_run_seconds"]:
        findings.append(flag("freeze_proxy", times[best[1]], times[best[2]],
                             "连续样本近乎相同，核对静止表演、重复帧或冻结；采样间不能证明冻结。"))
    for idx in range(len(jumps) - 2):
        a, b, c = jumps[idx:idx + 3]
        if (max(gaps[idx:idx + 3]) <= .35 and min(abs(a), abs(b), abs(c)) >= _THRESHOLDS["alternating_luma_delta"]
                and a * b < 0 and b * c < 0):
            findings.append(flag("luma_flicker_proxy", times[idx], times[idx + 3],
                                 "采样亮度反向来回跳动；也可能是剧情光效或遮挡。"))
            break
    for idx in range(1, len(diffs) - 1):
        if (max(gaps[idx - 1:idx + 2]) <= .5 and diffs[idx] >= _THRESHOLDS["abrupt_change_mae"]
                and max(diffs[idx - 1], diffs[idx + 1]) <= _THRESHOLDS["neighbor_mae"]):
            findings.append(flag("abrupt_transition_proxy", times[idx], times[idx + 1],
                                 "相邻稳定片段间画面突变；核对硬切、动作遮挡或不连续。"))
            if sum(row["code"] == "abrupt_transition_proxy" for row in findings) >= 4:
                break

    shifts = _global_motion(samples)
    valid = {i: v for i, v in enumerate(shifts) if v is not None and gaps[i] <= .35 and diffs[i] < .20}
    moving = [i for i, v in valid.items() if v >= _THRESHOLDS["locked_shift_diagonal_fraction"]]
    if camera_intent == "locked" and len(moving) >= max(2, math.ceil(len(valid) / 3)):
        findings.append(flag("locked_camera_motion_proxy", times[moving[0]], times[moving[-1] + 1],
                             "固定机位意图与主导画面位移可能不符；运镜与大主体运动须人工区分。"))
    return {"findings": findings, "metrics": {
        "maximum_pair_mae": round(max(diffs), 6) if diffs else None,
        "longest_sampled_repeat_seconds": round(best[0], 6),
        "maximum_luma_jump_normalized": round(max(map(abs, jumps)), 6) if jumps else None,
        "global_motion": {"basis": "phase_correlation_dominant_translation_proxy", "valid_pairs": len(valid),
                          "total_pairs": len(diffs), "large_shift_pairs": len(moving),
                          "median_frame_diagonal_fraction": round(median(valid.values()), 6) if valid else None},
        "thresholds": dict(_THRESHOLDS),
    }}
