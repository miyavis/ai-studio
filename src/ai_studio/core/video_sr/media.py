"""Bounded silent clip, source-preserving candidate remux and motion warnings."""
from __future__ import annotations

from fractions import Fraction
import re
import statistics
from pathlib import Path

from ai_studio.core.postprocess import evidence, media


MAX_OUTPUT = 512 << 20


def copy_master(root, plan, destination):
    with destination.open("xb") as stream:
        digest = evidence.fingerprint(root, plan["source"]["relpath"], copy_to=stream)
    if digest != plan["source"]["sha256"]:
        raise ValueError("正式源成片内容已经改变")
    source = plan["source"]
    return media.video_info(destination, frames=source["frames"], fps=24, size=source["size"],
                            exact_timestamps=True)


def extract(source, destination, plan):
    start, count = plan["start_frame"], plan["frames"]
    media.ff([*media.movie_input(source), "-map", "0:v:0", "-an", "-sn", "-dn",
              "-map_metadata", "-1", "-map_chapters", "-1", "-vf",
              f"trim=start_frame={start}:end_frame={start+count},settb=1/24,setpts=N",
              "-r", 24, "-fps_mode", "cfr", "-frames:v", count, "-c:v", "libx264", "-crf", 0,
              "-pix_fmt", "yuv420p", "-threads", 2, "-video_track_timescale", 60000, destination],
             timeout=180)
    info = media.video_info(destination, frames=count, fps=24, size=plan["source"]["size"],
                            exact_timestamps=True)
    if info["has_audio"] or not 0 < destination.stat().st_size <= MAX_OUTPUT:
        raise ValueError("超分输入须是有界、精确时窗的静音源片")
    verify_window(source,destination,plan)



def _pixel_hashes(path, count, window=0, *, pix_fmt=None):
    filters = f"trim=start_frame={window}:end_frame={window+count}"
    if pix_fmt is not None:
        filters += ",format=" + pix_fmt
    output = media._run(media.ffmpeg_bin(), ["-v", "error", "-nostdin", "-protocol_whitelist", "file",
        *media.movie_input(path), "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", filters,
        "-frames:v", count, "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads", 1,
        "-f", "framehash", "-hash", "sha256", "pipe:1"], timeout=120)
    rows = [line.rsplit(",", 1)[-1].strip() for line in output.decode("ascii").splitlines()
            if line and not line.startswith("#")]
    if len(rows) != count or any(not re.fullmatch(r"[a-f0-9]{64}", row) for row in rows):
        raise ValueError("无法核验逐帧解码像素摘要")
    return rows


def verify_window(original, clip, plan):
    """The prepared file must decode to the exact selected source pixels."""
    count, start = plan["frames"], plan["start_frame"]
    if (_pixel_hashes(original,count,start,pix_fmt="yuv420p") !=
            _pixel_hashes(clip,count,pix_fmt="yuv420p")):
        raise ValueError("绑定输入不是原批准源成片对应镜内的精确解码像素")


def _native_silent(silent, plan):
    """The native graph creates square-pixel tensors but PyAV can omit SAR.

    Accept only a missing SAR for this exact, history-bound picture recipe.
    Explicit non-square metadata, orientation, unexpected tracks, sizes and
    timestamp anomalies are all errors before any normalization. No FFmpeg
    transform is allowed to repair a wrong frame count or frame rate.
    """
    frames, size = plan["frames"], plan["size"]
    streams = media._probe(silent, ["-show_streams"])["streams"]
    if [s.get("codec_type") for s in streams] != ["video"]:
        raise ValueError("SeedVR2 候选应只包含静音视觉流")
    video = streams[0]
    sar = video.get("sample_aspect_ratio")
    dar = video.get("display_aspect_ratio")
    try:
        tb = Fraction(video["time_base"])
        if (sar not in (None, "N/A", "0:1", "1:1")
                or (dar not in (None, "N/A", "0:1") and Fraction(dar.replace(":", "/")) != Fraction(*size))
                or video.get("disposition", {}).get("attached_pic", 0)
                or video.get("side_data_list") or video["codec_name"] != "h264"
                or video.get("pix_fmt") not in ("yuv420p","yuv422p","yuv444p","yuvj420p","yuvj422p","yuvj444p")
                or Fraction(video["avg_frame_rate"]) != 24 or Fraction(video["r_frame_rate"]) != 24
                or int(video["nb_frames"]) != frames or int(video["start_pts"]) != 0
                or int(video["duration_ts"]) * tb != Fraction(frames, 24)
                or [video["width"],video["height"]] != list(size)):
            raise ValueError("SeedVR2 原候选非批准方像素画布/帧时基，拒绝修饰非方像素或变速")
        rows = media._probe(silent, ["-select_streams","v:0","-show_frames","-show_entries",
            "frame=best_effort_timestamp,width,height,pix_fmt:frame_side_data=side_data_type"])["frames"]
        if (len(rows) != frames or any(
                Fraction(int(row["best_effort_timestamp"])) * tb != Fraction(i,24)
                or [row["width"],row["height"]] != list(size) or row["pix_fmt"] != video["pix_fmt"]
                or any("display matrix" in str(sd.get("side_data_type","")).casefold()
                       for sd in row.get("side_data_list",[])) for i,row in enumerate(rows))):
            raise ValueError("SeedVR2 原候选实解码帧不能证明精确时基与无旋转尺寸")
    except (KeyError,TypeError,ZeroDivisionError) as exc:
        raise ValueError("SeedVR2 原候选缺少必要的视频时序/画幅证明") from exc
    if sar == "1:1":
        return silent, "explicit_square_pixels"
    # Only update the H.264 VUI/container SAR, without re-encoding or modifying
    # pixels: https://ffmpeg.org/ffmpeg-bitstream-filters.html#h264_005fmetadata
    normalized = silent.with_name("square-silent.mp4")
    media.ff([*media.movie_input(silent),"-map","0:v:0","-c:v","copy","-sn","-dn",
              "-map_metadata","-1","-map_chapters","-1","-bsf:v","h264_metadata=sample_aspect_ratio=1/1",
              "-aspect",f"{size[0]}:{size[1]}","-video_track_timescale",60000,normalized], timeout=60)
    info = media.video_info(normalized, frames=frames, fps=24, size=size, exact_timestamps=True)
    if (info["has_audio"] or _pixel_hashes(silent,frames) != _pixel_hashes(normalized,frames)):
        raise ValueError("补齐方像素元数据改变了视频实解码像素或流")
    return normalized, "missing_sar_normalized_metadata_only_pixel_hash_verified"


def _luma_frames(path, count):
    output = media._run(media.ffmpeg_bin(), ["-v", "error", "-nostdin", "-protocol_whitelist", "file",
                        *media.movie_input(path), "-map", "0:v:0", "-vf", "scale=64:36:flags=area,format=gray",
                        "-an", "-sn", "-dn", "-frames:v", count, "-f", "rawvideo", "pipe:1"], timeout=45)
    frame_size = 64 * 36
    if len(output) != count * frame_size:
        raise ValueError("无法读取完整的低分辨率质检帧序列")
    return [output[i:i + frame_size] for i in range(0, len(output), frame_size)]


def motion_review(source_clip, candidate, count):
    before, after = _luma_frames(source_clip, count), _luma_frames(candidate, count)
    def diff(rows):
        return [sum(abs(x-y) for x,y in zip(a,b)) / len(a) for a,b in zip(rows, rows[1:])]
    src, out = diff(before), diff(after)
    collapsed = [i for i,(a,b) in enumerate(zip(before, after))
                 if statistics.fmean(a) > 16 and statistics.fmean(b) < 3]
    suspect = []
    for i,(a,b) in enumerate(zip(src,out), 1):
        vicinity = out[max(0,i-5):i-1] + out[i:min(len(out),i+4)]
        baseline = statistics.median(vicinity) if vicinity else 0
        if a >= 1.5 and baseline >= 1.5 and b < .5*baseline and b < .5*a:
            suspect.append(i)
    periodic = len(suspect) >= 3 and max(sum(i % 4 == k for i in suspect) for k in range(4)) >= .8*len(suspect)
    warnings = []
    if collapsed:
        warnings.append("possible_black_output")
    if periodic:
        warnings.append("possible_periodic_near_frozen_frames")
    elif suspect:
        warnings.append("possible_reduced_motion")
    return {"status": "needs_review", "method": "64x36-luma-difference-heuristic",
            "suspect_motion_frames": suspect, "black_candidate_frames": collapsed,
            "warnings": warnings, "perceptual_quality_verified": False}


def finish(original, silent, final, plan, source_info):
    silent, sar_status = _native_silent(silent, plan)
    verified = media.video_info(silent, frames=plan["frames"], fps=24, size=plan["size"],
                                exact_timestamps=True)
    if verified["has_audio"]:
        raise ValueError("SeedVR2 候选不应携带模型生成或重编码音轨")
    whole = plan["start_frame"] == 0 and plan["frames"] == plan["source"]["frames"]
    signature = media.audio_signature(original, source_info["has_audio"]) if whole else None
    if signature is not None:
        media.ff([*media.movie_input(silent), *media.movie_input(original), "-map", "0:v:0",
                  "-map", "1:a:0", "-c", "copy", "-sn", "-dn", "-map_metadata", "-1",
                  "-map_chapters", "-1", "-video_track_timescale", 60000, final], timeout=60)
    else:
        # Candidate picture is already immutable and independently probed.
        final.write_bytes(silent.read_bytes())
    output = media.video_info(final, frames=plan["frames"], fps=24, size=plan["size"],
                              exact_timestamps=True)
    if media.audio_signature(final, output["has_audio"]) != signature:
        raise ValueError("超分候选与原批准 AAC 音轨逐包内容/时序不一致")
    return {"audio_status": "exact_original_aac_packets_preserved" if signature is not None else
                            ("silent_source" if whole else "silent_partial_picture_original_master_unchanged"),
            "audio_signature": signature, "sar_status": sar_status}
