"""Approved local dialogue timing QC; no synthesis, semantic scoring or new assets."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import subprocess

from .media import HZ, audio_duration as _audio_duration, pin, probe_video as _probe_video
from .media import read_audio_db as _read_audio_db, read_roi_activity as _read_roi_activity, verify
from .signals import MIN_COVERAGE, compare, empty_timing, finding, sample_coverage


def _number(value, *, lo=0., hi=30.):
    if type(value) not in (int,float) or not lo <= value <= hi:
        raise ValueError("口型质检时间或坐标超出范围")
    return float(value)


def _window(window):
    if (not isinstance(window, dict)
            or set(window) - {"video_start", "audio_start", "duration", "speech_windows"}):
        raise ValueError("口型质检需要明确的分析 window")
    duration = _number(window.get("duration"), lo=0.001)
    start_video = _number(window.get("video_start", 0), hi=7200)
    start_audio = _number(window.get("audio_start", 0), hi=7200)
    windows = window.get("speech_windows")
    if not isinstance(windows, list) or not 1 <= len(windows) <= 128:
        raise ValueError("口型质检需要有序的已标注对白区段")
    starts_ends = []
    for row in windows:
        if not isinstance(row, (list,tuple)) or len(row) != 2:
            raise ValueError("对白区段需要 start/end 秒")
        start, end = (_number(v, hi=duration) for v in row)
        if not start < end or (starts_ends and start < starts_ends[-1][1]):
            raise ValueError("对白区段不得逆序、重叠或为空")
        starts_ends.append((start,end))
    return {"duration":duration,"video_start":start_video,"audio_start":start_audio,
            "speech_windows":[list(x) for x in starts_ends]}


def _roi(roi):
    if (not isinstance(roi, dict) or set(roi) != {"x","y","width","height","approved","locked_framing"}
            or roi["approved"] is not True or roi["locked_framing"] is not True):
        raise ValueError("仅使用经人批准且明确固定机位的嘴部区域")
    box = {k:_number(roi[k], hi=1.) for k in ("x","y","width","height")}
    if (min(box["width"],box["height"]) < .02 or max(box["width"],box["height"]) > .65
            or box["x"]+box["width"] > 1 or box["y"]+box["height"] > 1):
        raise ValueError("嘴部区域不得越出画面、过小或占大部分画面")
    return box


def _observations(observations, video_pin, duration, n):
    if (not isinstance(observations, dict) or set(observations) != {"video_sha256", "approved", "samples"}
            or observations["approved"] is not True or observations["video_sha256"] != video_pin["sha256"]):
        raise ValueError("嘴部观察须经人批准且绑定此候选的精确 SHA-256")
    rows = observations["samples"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= n:
        raise ValueError("嘴部观察需要每 50ms 最多一个含时间、活动量和置信度的样本")
    values = [None] * n
    last = -1
    for row in rows:
        if not isinstance(row,(list,tuple)) or len(row) != 3:
            raise ValueError("嘴部观察需要时间、活动量和置信度")
        t = _number(row[0], hi=duration)
        index = math.floor(t * HZ + 1e-9)
        if index <= last or index >= n:
            raise ValueError("嘴部观察须按时间严格递增且落在本次分析窗口内")
        amount, confidence = (_number(x, hi=1.) for x in row[1:])
        last = index
        if confidence >= .7:
            values[index] = amount
    return values


def inspect_lip_sync(project_dir, video, audio, *, speaker, window, roi=None, observations=None,
                     mode="dialogue", overlap=False):
    """Advisory QC for an authenticated video and explicitly authorized existing audio.

    Use shot-relative time for spoken windows and reviewed per-sample measurements.
    ROI is limited to an authored stable mouth framing; it never picks a face.
    """
    result = {"schema_version":1, "status":"needs_review", "measurement_status":"manual_only",
              "basis":"audio-energy-vs-mouth-activity-proxy-not-phoneme-accuracy",
              "review_required":True, "timing_proxy":empty_timing(), "findings":[]}
    try:
        if mode not in {"dialogue", "singing", "voiceover", "none"} or type(overlap) is not bool:
            raise ValueError("未知口型分析模式")
        if mode in {"voiceover", "none"}:
            result["findings"].append(finding("no_visible_speech_expected",
                "画外旁白或无对白不应驱动画内口型；如有听众，人工核对听众是否闭嘴，未作同步评分。"))
            return result
        if mode == "singing" or overlap:
            result["findings"].append(finding("unsupported_sync_evidence",
                "演唱或声部重叠不适用单说话人活动比较；请对照实际演唱节拍或各声部人工质检。"))
            return result
        if roi is None and observations is None:
            result["findings"].append(finding("mouth_evidence_missing",
                "缺少经批准的单人嘴部区域或绑定候选的观察数据，未检测口型。"))
            return result
        if roi is not None and observations is not None:
            raise ValueError("一次只能选择固定嘴部区域或已批准的观察数据")
        if not isinstance(speaker,str) or not speaker.strip() or len(speaker) > 128:
            raise ValueError("需明确本镜画内说话角色，不能自动猜脸")
        window = _window(window)
        duration = window["duration"]
        if duration < 1.:
            result["findings"].append(finding("short_analysis_window",
                "分析窗口不足 1 秒，无法稳定对照口型先后，请人工复核。"))
            return result
        n = math.floor(duration * HZ + 1e-8)
        box = _roi(roi) if roi is not None else None
        root = Path(project_dir).resolve(strict=True)
        video_path, vs, vpin = pin(root, video, video=True)
        audio_path, aus, apin = pin(root, audio)
        mouth = _observations(observations, vpin, duration, n) if box is None else None
        meta = _probe_video(video_path)
        audio_length = _audio_duration(audio_path)
        if not isinstance(meta.get("duration"),(int,float)) or not isinstance(audio_length,(int,float)):
            raise ValueError("无法确认视频或音轨的真实 window 时长")
        if (window["video_start"] + duration > meta["duration"] + 0.025
                or window["audio_start"] + duration > audio_length + 0.025):
            raise ValueError("分析 window 超出视频或音轨时长")
        if box is not None and not HZ <= (meta.get("fps") or 0) <= 240:
            result["findings"].append(finding("unsupported_video_sampling",
                "视频帧率不足或未确认，不能进行稳定区域活动测量；需人工审核。"))
            return result
        db = _read_audio_db(audio_path, window["audio_start"], duration)[:n]
        guard = 0
        if box is not None:
            mouth, guard = _read_roi_activity(video_path, window["video_start"], duration, box, meta)
        verify(root, video_path, vs, vpin)
        verify(root, audio_path, aus, apin)
        mouth = mouth[:n] + [None] * max(0,n-len(mouth))
        db += [None] * (n-len(db))
        coverage = sample_coverage(db, mouth, n)
        method = "approved_fixed_mouth_roi" if box is not None else "approved_bound_mouth_observations"
        result.update(window=window, speaker=speaker, method=method, inputs={"video":vpin,"audio":apin},
                      coverage=coverage)
        if box is not None:
            result["mouth_evidence"] = {"roi_normalized":box,"locked_framing":True,
                                        "framing_motion_samples":guard}
        else:
            evidence = json.dumps(observations,sort_keys=True,separators=(",",":"),allow_nan=False)
            result["mouth_evidence"] = {"observation_sha256":hashlib.sha256(evidence.encode()).hexdigest(),
                                        "confidence_gate":0.7}
        if guard >= n*.15:
            result["findings"].append(finding("roi_framing_motion",
                "嘴部区域边缘有明显运动，可能为运镜、转头或遮挡；固定区域证据不可靠。"))
            return result
        if coverage["fraction"] < MIN_COVERAGE:
            result["findings"].append(finding("low_mouth_sample_coverage",
                "无充分且高可信的配对嘴部/音轨样本，无法判断对齐。"))
            return result
        status, timing, findings = compare(db, mouth, window["speech_windows"], method)
        result.update(measurement_status=status, timing_proxy=timing, findings=findings)
        return result
    except FileNotFoundError as exc:
        result.update(status="blocked", measurement_status="unavailable",
                      findings=[{"code":"media_or_tool_missing","status":"blocked","message":str(exc)}])
    except (ValueError, OSError, RuntimeError, TypeError, subprocess.TimeoutExpired, OverflowError) as exc:
        result.update(status="blocked", measurement_status="unavailable",
                      findings=[{"code":"media_or_evidence_invalid","status":"blocked","message":str(exc)}])
    return result
