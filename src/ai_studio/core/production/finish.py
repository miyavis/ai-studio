"""Non-destructive visual finishing. This module never creates audio."""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from ai_studio.core.media.publication import publish_file
from ai_studio.core.media.utils import ffmpeg_bin
from .qc import IMAGE_EXTENSIONS, IMAGE_MATTE, VIDEO_FORMATS, _file_version, _probe_video, project_path, sha256_file

# Fixed, auditable presets; never interpolate user-defined FFmpeg filter expressions.
_LOOKS = {
    "neutral": (1.0, 1.0),
    "contrast": (1.12, 1.06),
    "muted": (1.02, 0.72),
}


def _validate_size(width, height, *, video):
    if width is None and height is None:
        return
    for value in (width, height):
        if type(value) is not int or not 16 <= value <= 8192 or (video and value % 2):
            raise ValueError("目标宽高必须同时指定为 16–8192 的整数，视频宽高必须是偶数")


def _finish_image(source, tmp, ext, width, height, look):
    try:
        from PIL import Image, ImageEnhance, ImageOps
    except ImportError as exc:
        raise FileNotFoundError("缺少 Pillow，不能处理图片") from exc
    contrast, color = _LOOKS[look]
    try:
        with Image.open(source, formats=["PNG", "JPEG", "WEBP"]) as original:
            if getattr(original, "n_frames", 1) != 1:
                raise ValueError("仅支持单帧静态图片")
            if original.width * original.height > 64_000_000:
                raise ValueError("图片超过 6400 万像素后期处理上限")
            oriented = ImageOps.exif_transpose(original)
            rgba = oriented.convert("RGBA")
            base = Image.new("RGBA", rgba.size, IMAGE_MATTE)
            base.alpha_composite(rgba)
            image = base.convert("RGB")
            if look != "neutral":
                image = ImageEnhance.Contrast(image).enhance(contrast)
                image = ImageEnhance.Color(image).enhance(color)
            if width is not None:
                image = ImageOps.pad(image, (width, height), method=Image.Resampling.LANCZOS, color=IMAGE_MATTE)
            format_name = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}[ext]
            image.save(tmp, format=format_name)
            return {"width": image.width, "height": image.height, "audio": "none"}
    except Image.DecompressionBombError as exc:
        raise ValueError("图片尺寸过大") from exc


def _finish_video(source, tmp, width, height, look, preserve_audio):
    binary = ffmpeg_bin()
    if not binary:
        raise FileNotFoundError("未找到 FFmpeg，不能导出视频")
    input_audio = _probe_video(source)["audio_streams"]
    filters = []
    contrast, color = _LOOKS[look]
    if look != "neutral":
        filters.append(f"eq=contrast={contrast:.3f}:saturation={color:.3f}")
    if width is not None:
        filters.extend([f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black", "setsar=1"])
    args = [binary, "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file",
            "-f", VIDEO_FORMATS[source.suffix.lower()], "-i", str(source),
            "-map", "0:v:0", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"]
    if filters:
        args.extend(["-vf", ",".join(filters)])
    if preserve_audio and input_audio:
        # Stream copy, no encoding/audio filters, no fetching or new material.
        args.extend(["-map", "0:a", "-c:a", "copy"])
    else:
        args.append("-an")
    args.extend(["-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
                 "-movflags", "+faststart", "-f", "mp4", str(tmp)])
    try:
        result = subprocess.run(args, capture_output=True, check=False, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("视频后期处理超时，未写入目标文件") from exc
    if result.returncode:
        raise RuntimeError("视频导出失败；如果保留了原音轨，请确认其编解码格式可直接封装进 MP4")
    info = _probe_video(tmp)
    expect_audio = input_audio if preserve_audio else 0
    if info["audio_streams"] != expect_audio:
        raise RuntimeError("输出音轨与授权选项不一致，未写入目标文件")
    return {"width": info["width"], "height": info["height"],
            "duration": info["duration"], "audio": "source_stream_copy" if expect_audio else
            "no_source_audio" if preserve_audio else "omitted", "audio_streams": info["audio_streams"]}


def finish_visual(project_dir, source, destination, *, width=None, height=None,
                  look="neutral", preserve_audio=False) -> dict:
    """Grade, fit, and export an existing visual input to a *new* file.

    Audio is omitted by default. Explicit preserve_audio permits stream copy of
    source audio, not synthesis or remix. Existing destinations are never replaced.
    """
    src, _ = project_path(project_dir, source)
    dst, label = project_path(project_dir, destination)
    if src.resolve() == dst.resolve():
        raise ValueError("导出必须使用新路径，不能覆盖源素材")
    if not src.is_file():
        raise FileNotFoundError("源素材不存在或不是普通文件")
    source_version = _file_version(src)
    if dst.exists() or dst.is_symlink():
        raise FileExistsError("目标文件已存在，不会覆盖")
    if not isinstance(look, str) or look not in _LOOKS:
        raise ValueError("配色预设必须是 neutral、contrast 或 muted")
    if type(preserve_audio) is not bool:
        raise ValueError("保留源音轨必须显式设置为布尔值")
    input_ext, output_ext = src.suffix.lower(), dst.suffix.lower()
    video = input_ext in VIDEO_FORMATS
    if video and output_ext != ".mp4":
        raise ValueError("视频导出目标必须是 .mp4")
    if not video and (input_ext not in IMAGE_EXTENSIONS or output_ext not in IMAGE_EXTENSIONS):
        raise ValueError("仅支持 MP4/MOV/MKV/WebM 视频和 PNG/JPEG/WebP 静态图片")
    if not video and preserve_audio:
        raise ValueError("静态图片不含可保留的音轨")
    _validate_size(width, height, video=video)
    dst.parent.mkdir(parents=True, exist_ok=True)
    project_path(project_dir, label)  # recheck containment after creating parents
    fd, name = tempfile.mkstemp(prefix=".ai-studio-finish-", suffix=dst.suffix.lower(), dir=dst.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        result = (_finish_video(src, tmp, width, height, look, preserve_audio) if video else
                  _finish_image(src, tmp, output_ext, width, height, look))
        if _file_version(src) != source_version:
            raise RuntimeError("源素材在导出期间被改动，未写入目标文件")
        digest = sha256_file(tmp)
        # Link is atomic and fails when a concurrent exporter already used the
        # destination. Never silently downgrade to os.replace (which overwrites).
        publish_file(tmp, dst, digest)
        return {"schema_version": 1, "status": "success", "path": label,
                "kind": "video" if video else "image", "look": look, "sha256": digest, **result}
    finally:
        tmp.unlink(missing_ok=True)
