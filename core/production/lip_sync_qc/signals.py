"""Conservative activity/energy comparisons; not a phoneme or face detector."""
from __future__ import annotations

from itertools import groupby
import math
from statistics import correlation, fmean

from .media import HZ

LAG_LIMIT = 0.5
MIN_COVERAGE = 0.8


def quantile(signal, frac):
    ordered = sorted(signal)
    if not ordered:
        return None
    return ordered[round((len(ordered) - 1) * frac)]


def empty_timing():
    return {"lag_seconds": None, "lag_confidence": "unavailable",
            "lag_search_range_seconds": [-LAG_LIMIT, LAG_LIMIT],
            "sample_interval_seconds": 1 / HZ,
            "sign_convention": "positive means mouth activity later than audio energy"}


def smooth(values, radius=1):
    # One missing measurement remains missing, never bridge unverified gaps.
    return [None if val is None else fmean(x for x in values[max(0,i-radius):i+radius+1] if x is not None)
            for i,val in enumerate(values)]


def estimate_lag(audio, mouth):
    scores = []
    limit = round(LAG_LIMIT * HZ)
    audio = smooth(audio)
    mouth = smooth(mouth)
    n = len(audio)
    for lag in range(-limit, limit + 1):
        pairs = [(audio[i], mouth[i+lag]) for i in range(max(0,-lag), min(n,n-lag))
                 if audio[i] is not None and mouth[i+lag] is not None]
        if len(pairs) < max(16, math.ceil(0.7 * n)):
            continue
        x, y = zip(*pairs)
        if min(x) == max(x) or min(y) == max(y):
            continue
        scores.append((correlation(x,y), lag))
    if not scores:
        return None
    score, lag = max(scores, key=lambda r: (r[0], -abs(r[1])))
    alternatives = [s for s, other in scores if abs(other - lag) >= 3]
    if score < 0.60 or abs(lag) == limit or (alternatives and score - max(alternatives) < 0.09):
        return None
    return lag / HZ


def finding(code, message, **extra):
    return {"code": code, "status": "needs_review", "message": message, **extra}


def sample_coverage(db, mouth, n):
    measured_audio = sum(x is not None for x in db)
    measured_mouth = sum(x is not None for x in mouth)
    paired = sum(all(x is not None for x in pair) for pair in zip(db, mouth))
    return {"expected_samples": n, "audio_samples": measured_audio, "mouth_samples": measured_mouth,
            "paired_samples": paired, "fraction": round(paired/n, 4)}


def spans(mask, *, minimum=4, cap=6):
    windows = []
    for take, group in groupby(enumerate(mask), key=lambda row: row[1]):
        run = list(group)
        if take and len(run) >= minimum:
            windows.append({"start_seconds": run[0][0] / HZ, "end_seconds": (run[-1][0] + 1) / HZ})
    return windows[:cap]


def compare(db, mouth, windows, method):
    """Both signals on the shot-relative grid; only flag credible activity clues."""
    measured = [x for x in db if x is not None]
    peak = max(measured, default=-100.)
    timing = empty_timing()
    if peak < -50:
        return "manual_only", timing, [finding("audio_silent_or_too_quiet", "已授权音轨在该窗口静音或过低；口型不同步未测。")]
    floor = quantile(measured, .2)
    if quantile(measured, .9) - floor < 12:
        return "manual_only", timing, [finding("audio_activity_ambiguous", "音轨没有足够可分辨的活动/停顿，不能判断先后。")]
    threshold = max(-48., floor + 9, peak - 32)
    energy = [None if x is None else float(x >= threshold) for x in db]
    expected = [any(start <= (i+.5)/HZ < end for start,end in windows) for i in range(len(db))]
    in_window = [a for a, b in zip(energy, expected) if b and a is not None]
    outside = [a for a, b in zip(energy, expected) if not b and a is not None]
    if (len(in_window) < 5 or len(outside) < 5 or fmean(in_window) < .45 or fmean(outside) > .35):
        return "manual_only", timing, [finding("audio_activity_window_conflict", "已有音轨的能量活动与作者标注的对白段不够吻合；请先人工核对音轨、停顿或底噪。")]
    timing["audio_active_fraction"] = round(fmean(x for x in energy if x is not None), 4)
    levels = [v for v in mouth if v is not None]
    mouth_spread = (quantile(levels, .9) or 0.) - (quantile(levels, .2) or 0.)
    if mouth_spread < (.012 if method == "approved_fixed_mouth_roi" else .07):
        return "manual_only", timing, [finding("mouth_activity_unobservable", "嘴部证据变化不足；可能是未说话、区域失配、太小或遮挡。需人工复核。")]
    lag = estimate_lag(energy, mouth)
    messages = []
    if lag is not None:
        timing.update(lag_seconds=round(lag, 3), lag_confidence="moderate")
        if abs(lag) >= .15:
            code = "mouth_activity_late" if lag > 0 else "mouth_activity_early"
            when = "晚于" if lag > 0 else "早于"
            messages.append(finding(code, f"嘴部活动代理约 {abs(lag):.2f}s {when}音轨活动，请逐帧核对。"))
    else:
        messages.append(finding("lag_not_resolved", "活动相关性没有唯一稳定的峰值；不报告时间偏移。"))
    cut = (quantile(levels,.25) or 0.) + .45 * mouth_spread
    # Ignore normal interpolation around actual audio transitions.
    quiet_motion = [v is not None and v > cut and i >= 3 and i < len(db)-3
                    and all(x == 0 for x in energy[i-3:i+4]) for i,v in enumerate(mouth)]
    for span in spans(quiet_motion):
        messages.append(finding("mouth_activity_in_quiet", "音轨低能量段观察到嘴部区域活动，请核对是否应闭嘴。", **span))
    if not messages:
        messages.append(finding("no_clear_timing_flag", "未发现明确活动时序异常；仍须人工核对实际音素、口型及说话人。"))
    return ("measured" if lag is not None else "manual_only"), timing, messages
