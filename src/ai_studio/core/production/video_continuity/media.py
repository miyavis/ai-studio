from __future__ import annotations

import math
from pathlib import Path
import re
import stat
import subprocess

from ai_studio.core.media.utils import ffmpeg_bin
from .analysis import HEIGHT, MAX_SAMPLES, PIXELS, WIDTH

_SHA = re.compile(r"[a-f0-9]{64}\Z")
_SHOWINFO = rb"^\[Parsed_showinfo_\d+ @ [^\]\r\n]+\]\s*"
_PTS = re.compile(_SHOWINFO + rb"n:\s*\d+\s+pts:\s*(-?\d+)\b", re.M)
_TIME_BASE = re.compile(_SHOWINFO + rb"config in time_base:\s*(\d+)/(\d+)", re.M)
MAX_BYTES = 512 * 1024 * 1024
MAX_DURATION = 60


def _regular_no_links(project_dir, raw):
    from ..qc import project_path

    path, label = project_path(project_dir, raw)
    root = Path(project_dir).resolve(strict=True)
    current = root
    for part in Path(label).parts:
        current = current / part
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("质检候选不接受符号链接或重解析点")
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BYTES:
        raise ValueError("质检候选必须是非空常规文件且不超过 512 MiB")
    return path, label


def pinned(project_dir, record):
    from ..qc import VIDEO_FORMATS, _file_version, sha256_file

    if not isinstance(record, dict) or not isinstance(record.get("sha256"), str) or not _SHA.fullmatch(record["sha256"]):
        raise ValueError("需要已经审定的候选路径及 SHA-256")
    path, label = _regular_no_links(project_dir, record.get("path"))
    if path.suffix.lower() not in VIDEO_FORMATS or record.get("kind", "video") != "video":
        raise ValueError("时间连续性检查只接受支持的视频容器")
    version = _file_version(path)
    if sha256_file(path) != record["sha256"] or version != _file_version(path):
        raise ValueError("候选与 SHA-256 不符或检查期间改动")
    return path, {"path": label, "sha256": record["sha256"]}, version


def metadata(path):
    from ..qc import _probe_video

    result = _probe_video(path)
    fps, duration = result.get("fps"), result.get("duration")
    width, height = result.get("width"), result.get("height")
    if (type(fps) not in (float, int) or not math.isfinite(fps) or not 0 < fps <= 120
            or type(duration) not in (float, int) or not math.isfinite(duration) or not 0 < duration <= MAX_DURATION
            or type(width) is not int or type(height) is not int or min(width, height) <= 0
            or width * height > 16_000_000):
        raise ValueError("需要可探测的视频时长/帧率，本检查上限 60 秒、120 fps、1600 万像素")
    return result


def _decode(path, filter_, *, start=0, count):
    from ..qc import VIDEO_FORMATS

    binary = ffmpeg_bin()
    if not binary:
        raise FileNotFoundError("缺少 FFmpeg，无法抽帧")
    args = [binary, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info", "-protocol_whitelist", "file",
            "-copyts", "-start_at_zero", "-filter_threads", "1", "-threads", "1", "-max_pixels", "16000000"]
    if start:
        args += ["-ss", f"{start:.6f}"]
    args += ["-f", VIDEO_FORMATS[path.suffix.lower()], "-i", str(path), "-map", "0:v:0", "-an", "-sn", "-dn",
             "-vf", f"{filter_}scale={WIDTH}:{HEIGHT}:flags=area,format=gray,showinfo=checksum=0",
             "-fps_mode", "passthrough", "-frames:v", str(count)]
    args += ["-threads", "1", "-f", "rawvideo", "pipe:1"]
    proc = subprocess.run(args, capture_output=True, timeout=12, check=False)
    pts = _PTS.findall(proc.stderr)
    if (proc.returncode or len(proc.stdout) % PIXELS or len(pts) != len(proc.stdout) // PIXELS
            or len(pts) > count):
        raise ValueError("无法将解码画面和真实采样时间戳可靠对应")
    if not pts:
        return []
    bases = _TIME_BASE.findall(proc.stderr)
    if len(bases) != 1 or not all(int(n) > 0 for n in bases[0]):
        raise ValueError("抽帧缺少可靠的时间基准")
    num, den = map(int, bases[0])
    rows = [(int(t) * num / den, proc.stdout[i * PIXELS:(i + 1) * PIXELS]) for i, t in enumerate(pts)]
    times = [t for t, _ in rows]
    if any(not math.isfinite(t) or t < 0 for t in times) or any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("解码时间戳异常")
    return rows


def edit_window(path, info, route):
    from ..director_compose import _cut_filter
    frames = route["timing"]["frames"]
    selection = _cut_filter(path, route)
    if (route["timing"]["fps"] != 24 or abs(info["fps"] - 24) > .01
            or frames / 24 > info["duration"] + .01):
        raise ValueError("素材与本次剪辑帧窗不一致")
    return dict(info, duration=frames/24, edit_frames=frames,
                edit_filter=selection + ",settb=1/24,setpts=N,")


def decode_samples(path, info):
    # select only real decoded frames; never duplicate via the fps filter.
    step = max(1 / 6, 1 / info["fps"], info["duration"] / (MAX_SAMPLES - 1))
    return _decode(path, info.get("edit_filter", "") + f"select=isnan(prev_selected_t)+gte(t-prev_selected_t+0.000001\\,{step:.9f}),",
                   count=MAX_SAMPLES)


def decode_tail(path, info):
    if "edit_filter" in info:
        index = info["edit_frames"] - 1
        tail = _decode(path, info["edit_filter"] + f"trim=start_frame={index},", count=1)
        if not tail or abs(tail[0][0] - index / 24) > .001:
            raise ValueError("无法定位成片剪辑点的末帧")
        return tail[0]
    start = max(0, info["duration"] - .8)
    samples = _decode(path, "", start=start, count=152)
    if not samples or len(samples) == 152 or abs(samples[-1][0] - info["duration"]) > max(.25, 2 / info["fps"]):
        raise ValueError("未取得可信的上一镜尾部样本")
    return samples[-1]


def ensure_unchanged(project_dir, original, version):
    _, _, latest = pinned(project_dir, original)
    if latest != version:
        raise ValueError("候选在质检期间发生变更")
