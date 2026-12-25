"""Bounded, local-only media measurements for advisory lip timing QC."""
from __future__ import annotations

from array import array
import json
import math
from pathlib import Path
import re
import stat
from statistics import fmean
import subprocess
import sys
from fractions import Fraction

from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from ..qc import VIDEO_FORMATS, project_path, sha256_file

HZ = 20
AUDIO_HZ = 8000
ROI_WIDTH, ROI_HEIGHT = 32, 24
AUDIO_FORMATS = {".wav":"wav", ".flac":"flac", ".mp3":"mp3", ".m4a":"mov",
                 ".ogg":"ogg", ".opus":"ogg", ".aac":"aac"}
SHA = re.compile(r"[0-9a-f]{64}\Z")


def file_state(root, relative):
    item = root
    for part in Path(relative).parts:
        if part.rstrip(" .") != part:
            raise ValueError("口型质检不接受路径别名")
        item /= part
        info = item.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise ValueError("口型质检不接受符号链接或重解析点")
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 1024 ** 3:
        raise ValueError("口型质检素材须为 1 GiB 以内的普通非空本地文件")
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)


def pin(root, spec, *, video=False):
    """Use caller-authenticated video receipt and explicitly approved separate audio."""
    if (not isinstance(spec, dict) or not isinstance(spec.get("sha256"), str)
            or not SHA.fullmatch(spec["sha256"])):
        raise ValueError("口型质检需要精确的小写 SHA-256 摘要")
    if not video and spec.get("approved") is not True:
        raise ValueError("口型质检只接受用户明确批准的已有音轨")
    if video and spec.get("kind", "video") != "video":
        raise ValueError("口型质检需要视频候选")
    path, relative = project_path(root, spec.get("path"))
    if path.suffix.lower() not in (VIDEO_FORMATS if video else AUDIO_FORMATS):
        raise ValueError("不支持该口型质检媒体容器")
    record = {"path": relative, "sha256": spec["sha256"]}
    state = file_state(root, relative)
    verify(root, path, state, record)
    return path, state, record


def verify(root, path, state, record):
    relative = record["path"]
    if (file_state(root, relative) != state or sha256_file(path) != record["sha256"]
            or file_state(root, relative) != state):
        raise ValueError("口型质检素材摘要不匹配或分析期间被改动")


def local_input(path, fmt):
    options = ["-protocol_whitelist", "file", "-f", fmt]
    if fmt == "mov":
        options += ["-enable_drefs", "0"]  # Never follow MOV external data references.
    return options + ["-i", str(path)]


def run(argv, *, timeout=20):
    result = subprocess.run(argv, capture_output=True, check=False, timeout=timeout)
    if result.returncode:
        raise ValueError("口型质检本地解码或探测失败")
    return result.stdout


def probe(path, formats):
    binary = ffprobe_bin()
    if not binary:
        raise FileNotFoundError("缺少 ffprobe，无法确认真实媒体时长及流")
    entries = ("stream=codec_type,width,height,avg_frame_rate,duration,start_time:"
               "stream_disposition=attached_pic:stream_side_data=rotation:stream_tags=rotate:"
               "format=duration,start_time")
    return json.loads(run([binary, "-v", "error", *local_input(path, formats[path.suffix.lower()]),
                           "-show_entries", entries, "-of", "json"]))


def number(raw, *, positive=False):
    try:
        val = float(raw)
    except (ValueError, TypeError, OverflowError):
        return None
    return val if math.isfinite(val) and (not positive or val > 0) else None


def probe_video(path):
    data = probe(path, VIDEO_FORMATS)
    streams = data.get("streams", [])
    videos = [s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")]
    if len(videos) != 1:
        raise ValueError("候选必须含唯一实际视频流")
    video = videos[0]
    width, height = video.get("width", 0), video.get("height", 0)
    if (type(width) is not int or type(height) is not int or min(width, height) <= 0
            or width * height > 4096 ** 2):
        raise ValueError("候选画布尺寸无效或超过分析上限")
    # The author approves the viewed ROI in this coordinate system. Reject rotated media.
    rotation = [video.get("tags", {}).get("rotate", 0)]
    rotation += [side.get("rotation", 0) for side in video.get("side_data_list", [])]
    if any(number(r) != 0 for r in rotation):
        raise ValueError("旋转标记不为 0，须先校正候选方向并重新审核嘴部区域")
    start = number(video.get("start_time"))
    container_start = number(data.get("format", {}).get("start_time"))
    if start is not None and abs(start - (container_start or 0)) >= 0.025:
        raise ValueError("视频流与容器起点不一致，无法可靠对照口型时间")
    try:
        fps = float(Fraction(video.get("avg_frame_rate") or "0/1"))
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        fps = 0
    duration = number(video.get("duration"), positive=True)
    if duration is None and all(s.get("codec_type") == "video" for s in streams):
        duration = number(data.get("format", {}).get("duration"), positive=True)
    return {"width": width, "height": height, "fps": fps, "duration": duration}


def audio_duration(path):
    data = probe(path, AUDIO_FORMATS)
    audio = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    if len(audio) != 1:
        raise ValueError("只分析明确的单音轨素材，不从混合容器猜选说话者")
    start = number(audio[0].get("start_time"))
    container_start = number(data.get("format", {}).get("start_time"))
    if start is not None and abs(start - (container_start or 0)) >= 0.025:
        raise ValueError("音轨与容器起点不一致，无法可靠对照口型时间")
    duration = number(audio[0].get("duration"), positive=True)
    if duration is None and all(s.get("codec_type") == "audio"
                                or s.get("disposition", {}).get("attached_pic")
                                for s in data.get("streams", [])):
        duration = number(data.get("format", {}).get("duration"), positive=True)
    return duration


def ffmpeg_input(path, fmt, start):
    binary = ffmpeg_bin()
    if not binary:
        raise FileNotFoundError("缺少 FFmpeg，无法测量已有素材")
    return [binary, "-nostdin", "-v", "error", "-xerror", "-threads", "1",
            "-ss", f"{start:.6f}", *local_input(path, fmt)]


def read_audio_db(path, start, duration):
    """Decode approved sound to temporary memory only; do not render/write audio."""
    raw = run([*ffmpeg_input(path, AUDIO_FORMATS[path.suffix.lower()], start),
               "-map", "0:a:0", "-vn", "-sn", "-dn", "-t", f"{duration:.6f}",
               "-ac", "1", "-ar", str(AUDIO_HZ), "-f", "s16le", "pipe:1"])
    if len(raw) % 2:
        raise ValueError("读取的音轨样本不完整")
    samples = array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    size = AUDIO_HZ // HZ
    result = []
    for start in range(0, len(samples) - size + 1, size):
        mean_square = fmean((s / 32768) ** 2 for s in samples[start:start+size])
        result.append(max(-100., 10 * math.log10(mean_square)) if mean_square else -100.)
    return result


_EDGE = tuple(y * ROI_WIDTH + x for y in range(ROI_HEIGHT) for x in range(ROI_WIDTH)
              if x < 4 or y < 4 or x >= ROI_WIDTH - 4 or y >= ROI_HEIGHT - 4)
_EDGE_SET = frozenset(_EDGE)
_CENTER = tuple(i for i in range(ROI_WIDTH * ROI_HEIGHT) if i not in _EDGE_SET)


def read_roi_activity(path, start, duration, roi, meta):
    left = round(roi["x"] * meta["width"])
    top = round(roi["y"] * meta["height"])
    right = round((roi["x"] + roi["width"]) * meta["width"])
    bottom = round((roi["y"] + roi["height"]) * meta["height"])
    width, height = right - left, bottom - top
    if min(width, height) < 16:
        raise ValueError("嘴部测量框不足 16 像素，须人工审核")
    vf = (f"crop={width}:{height}:{left}:{top}:exact=1,"
          f"scale={ROI_WIDTH}:{ROI_HEIGHT}:flags=area,format=gray,fps={HZ}")
    raw = run([*ffmpeg_input(path, VIDEO_FORMATS[path.suffix.lower()], start),
               "-map", "0:V:0", "-an", "-sn", "-dn", "-t", f"{duration:.6f}",
               "-vf", vf, "-threads", "1", "-f", "rawvideo", "pipe:1"])
    size = ROI_WIDTH * ROI_HEIGHT
    if len(raw) % size:
        raise ValueError("读取的画面样本不完整")
    frames = [raw[i:i+size] for i in range(0, len(raw), size)]
    result = [None] if frames else []
    framing_motion = 0
    for a, b in zip(frames, frames[1:]):
        delta = [abs(x-y) / 255 for x, y in zip(a, b)]
        guard = fmean(delta[i] for i in _EDGE)
        if guard > 0.045:
            framing_motion += 1
            result.append(None)
        else:
            result.append(max(0., fmean(delta[i] for i in _CENTER) - guard))
    return result, framing_motion
