"""Bounded offline FFmpeg operations and independent stream/timing checks."""
from __future__ import annotations

from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import subprocess

from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from ai_studio.core.production.pipeline import _bytes

_COMMON = ["-v", "error", "-nostdin", "-protocol_whitelist", "file"]


def _run(exe, args, *, timeout=60):
    try:
        return subprocess.run([exe, *map(str, args)], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        stderr = getattr(exc, "stderr", None) or ""
        if isinstance(stderr, bytes):
            stderr = stderr[-2048:].decode("utf-8", "replace")
        detail = " ".join(stderr.split())[-400:]
        raise ValueError("FFmpeg/ffprobe 处理失败或超时，不修改原成片" + (f" — {detail}" if detail else "")) from exc


def capabilities(*, motion):
    binary, probe = ffmpeg_bin(), ffprobe_bin()
    if not binary or not probe:
        raise ValueError("需要安装 FFmpeg 和 ffprobe")
    version = _run(binary, ["-version"]).decode("utf-8", "replace").splitlines()[0]
    probe_version = _run(probe, ["-version"]).decode("utf-8", "replace").splitlines()[0]
    filters = _run(binary, ["-hide_banner", "-filters"]).decode("utf-8", "replace")
    encoders = _run(binary, ["-hide_banner", "-encoders"]).decode("utf-8", "replace")
    required = ["scale", "pad", "trim", "setpts", "settb", "setsar", "format"]
    if motion:
        required.extend(["minterpolate", "tpad"])
    missing = [name for name in required if not re.search(r"\s" + re.escape(name) + r"\s", filters)]
    if missing or not re.search(r"\slibx264\s", encoders):
        raise ValueError("本机 FFmpeg 缺少所选滤镜或 libx264：" + ", ".join(missing))
    return {"ffmpeg": version, "ffprobe": probe_version, "video_encoder": "libx264",
            "scale": "lanczos", "motion": "minterpolate-mci" if motion else "none"}


def _probe(path, args):
    output = _run(ffprobe_bin(), ["-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", *args,
                                 "-of", "json", "-i", path], timeout=180)
    if len(output) > 256 << 20:
        raise ValueError("媒体校验数据超出安全上限")
    return json.loads(output)


def video_info(path, *, frames, fps, size, exact_timestamps=False):
    data = _probe(path, ["-show_streams"])
    streams = data["streams"]
    kinds = [s["codec_type"] for s in streams]
    if kinds not in (["video"], ["video", "audio"]):
        raise ValueError("只允许一条主视频和可选单条原音轨")
    video = streams[0]
    if (video.get("disposition", {}).get("attached_pic", 0) or video.get("sample_aspect_ratio") != "1:1"
            or video.get("side_data_list") or video.get("codec_name") != "h264"
            or Fraction(video["avg_frame_rate"]) != fps or Fraction(video["r_frame_rate"]) != fps
            or int(video.get("nb_frames", 0)) != frames or int(video["start_pts"]) != 0
            or int(video["duration_ts"]) * Fraction(video["time_base"]) != Fraction(frames, fps)
            or [video["width"], video["height"]] != list(size)):
        raise ValueError("源/派生视频画布、帧数或时基不符；拒绝变速、旋转和隐式拉伸")
    if exact_timestamps:
        rows = _probe(path, ["-select_streams", "v:0", "-show_frames", "-show_entries",
                             "frame=best_effort_timestamp"])["frames"]
        base = Fraction(video["time_base"])
        if len(rows) != frames or any(Fraction(int(x["best_effort_timestamp"])) * base != Fraction(i, fps)
                                     for i,x in enumerate(rows)):
            raise ValueError("视频实解码帧数/时间戳非连续恒定帧率")
    return {"size": list(size), "frames": frames, "fps": fps, "has_audio": len(streams) == 2}


def audio_signature(path, has_audio):
    if not has_audio:
        return None
    data = _probe(path, ["-select_streams", "a:0", "-show_streams", "-show_packets",
                        "-show_entries", "stream=codec_name,sample_rate,channels,time_base,start_pts,duration_ts:"
                        "packet=pts,dts,duration,size,data_hash:packet_side_data", "-show_data_hash", "sha256"])
    streams, packets = data["streams"], data["packets"]
    if len(streams) != 1 or streams[0].get("codec_name") != "aac" or not packets or any(
            not x.get("data_hash") for x in packets):
        raise ValueError("无法核验原 AAC 音轨及逐包内容")
    return {"metadata": streams[0], "packet_count": len(packets),
            "sha256": hashlib.sha256(_bytes(packets)).hexdigest()}


def ff(args, *, timeout):
    return _run(ffmpeg_bin(), [*_COMMON, "-xerror", "-n", *args], timeout=timeout)


def movie_input(path):
    return ["-f", "mov", "-enable_drefs", "0", "-i", str(path)]


def render_cut(source, row, size, fps, work, index, *, motion):
    begin, end = row["start_frame"], row["end_frame"]
    count = row["output_end_frame"] - row["output_start_frame"]
    w,h = size
    filters = f"trim=start_frame={begin}:end_frame={end},settb=1/24,setpts=N"
    if motion:
        # Four or more frames are needed for MC interpolation. Only clone
        # this shot's own boundaries, never feed pixels from its neighbor.
        edge = 2 * fps // 24
        filters += (f",tpad=start=2:start_mode=clone:stop=12:stop_mode=clone,settb=1/24,setpts=N,"
                    f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:scd=fdiff,"
                    f"trim=start_frame={edge}:end_frame={edge+count}")
    filters += (f",settb=1/{fps},setpts=N,scale={w}:{h}:flags=lanczos:force_original_aspect_ratio=decrease:"
                f"force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p")
    output = work / f"cut-{index:04d}.mp4"
    ff([*movie_input(source), "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1",
        "-map_chapters", "-1", "-vf", filters, "-filter_threads", "2",
        "-r", fps, "-fps_mode", "cfr", "-frames:v", count, "-c:v", "libx264", "-threads", "2",
        "-preset", "fast", "-crf", "17", "-video_track_timescale", "60000", output],
        timeout=max(180, min(3600, (end-begin)*5 if motion else (end-begin)*2)))
    video_info(output, frames=count, fps=fps, size=size, exact_timestamps=True)
    return output
