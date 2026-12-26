"""Local, read-only checks on ai-studio visual artifacts.

Pixel-difference flags are triage signals, not judgments about drawing quality,
character identity, anatomical correctness, or actual dialogue sync.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import subprocess
from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from fractions import Fraction
from pathlib import Path, PureWindowsPath
from statistics import fmean
from typing import Any

from ai_studio.core.media.utils import configured_media_binary, ffmpeg_bin, ffprobe_bin
from .repair_review import manual_review

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
IMAGE_MATTE = "black"  # Match the opaque visual delivery canvas.
VIDEO_FORMATS = {".mp4": "mov", ".mov": "mov", ".mkv": "matroska", ".webm": "matroska"}
_SAMPLE_SIZE = (64, 36)
_CURRENCY = re.compile(r"[A-Z]{3}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


_QC_TOOLS = ContextVar("ai_studio_qc_tools", default=None)


def qc_toolchain():
    """Resolve operator-configured QC tools independently of delivery encoders."""
    return (configured_media_binary("AI_STUDIO_QC_FFMPEG", ffmpeg_bin),
            configured_media_binary("AI_STUDIO_QC_FFPROBE", ffprobe_bin))


@contextmanager
def use_qc_toolchain(tools):
    token = _QC_TOOLS.set(tools)
    try:
        yield
    finally:
        _QC_TOOLS.reset(token)


def qc_toolchain_pin(tools):
    """Pin actual executables, not machine-specific paths, without altering QC results."""
    if not all(tools):
        raise FileNotFoundError("QC requires both FFmpeg and ffprobe; configure AI_STUDIO_QC_FFMPEG / AI_STUDIO_QC_FFPROBE")
    return {name: sha256_file(Path(path)) for name, path in zip(("ffmpeg_sha256", "ffprobe_sha256"), tools)}


def project_path(project_dir, value) -> tuple[Path, str]:
    """Constrain both input and output paths (including symlinks) to this project."""
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError("素材路径必须是非空工程相对路径")
    raw = str(value)
    if any(ord(c) < 32 for c in raw) or ":" in raw or PureWindowsPath(raw).drive:
        raise ValueError("素材路径必须是工程相对路径，不能包含控制字符或盘符")
    relative = Path(raw.replace("\\", "/"))
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError("素材路径必须是工程相对路径，不允许上级目录")
    root = Path(project_dir).resolve(strict=True)
    candidate = root / relative
    try:
        candidate.resolve().relative_to(root)
    except (ValueError, RuntimeError) as exc:
        raise ValueError("素材路径不能指向工程目录外") from exc
    return candidate, relative.as_posix()


def sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        sha = hashlib.sha256()
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            sha.update(chunk)
        return sha.hexdigest()


def _file_version(path: Path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _positive(value) -> float | None:
    return _nonnegative(value, positive=True)


def _nonnegative(value, *, positive=False) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    if not math.isfinite(value) or value < 0 or (positive and value <= 0):
        return None
    return value


def _probe_number(value) -> float | None:
    try:
        return _positive(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _run(args, *, timeout=15):
    process = subprocess.run(args, capture_output=True, timeout=timeout, check=False)
    if process.returncode:
        raise ValueError("本地解码或探测失败，请检查素材编码和文件完整性")
    return process.stdout


def _probe_video(path: Path) -> dict:
    selected = _QC_TOOLS.get()
    probe = selected[1] if selected is not None else configured_media_binary("AI_STUDIO_QC_FFPROBE", ffprobe_bin)
    if not probe:
        raise FileNotFoundError("未找到 ffprobe，无法确认视频的画面大小和时长")
    # Force known container demuxers rather than opening arbitrary playlists/documents.
    out = _run([probe, "-v", "error", "-protocol_whitelist", "file",
                "-f", VIDEO_FORMATS[path.suffix.lower()], "-i", str(path),
                "-show_entries", "stream=codec_type,width,height,avg_frame_rate,duration:format=duration",
                "-of", "json"])
    payload = json.loads(out)
    streams = payload.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video or not _positive(video.get("width")) or not _positive(video.get("height")):
        raise ValueError("素材不含可识别的视频画面")
    try:
        fps = _positive(float(Fraction(video.get("avg_frame_rate") or "0/1")))
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        fps = None
    duration = _probe_number(video.get("duration"))
    # Container duration may be dominated by a longer audio stream. Only use it
    # as a visual fallback if no audio is present.
    streams_audio = sum(s.get("codec_type") == "audio" for s in streams)
    if duration is None and streams_audio == 0:
        duration = _probe_number(payload.get("format", {}).get("duration"))
    return {"width": video["width"], "height": video["height"], "duration": duration,
            "fps": fps, "audio_streams": streams_audio}


def _sample_video(path: Path, duration: float, count: int) -> list[bytes]:
    selected = _QC_TOOLS.get()
    ffmpeg = selected[0] if selected is not None else configured_media_binary("AI_STUDIO_QC_FFMPEG", ffmpeg_bin)
    if not ffmpeg:
        raise FileNotFoundError("未找到 FFmpeg，无法检查视频帧")
    width, height = _SAMPLE_SIZE
    frames = []
    # At most 12 small, independently seeked frames. Subsegments never feed audio.
    for i in range(count):
        frame = _run([ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file",
                      "-ss", f"{duration * ((i + 0.5) / count):.6f}",
                      "-f", VIDEO_FORMATS[path.suffix.lower()], "-i", str(path),
                      "-map", "0:v:0", "-an", "-sn", "-dn", "-frames:v", "1",
                      "-vf", f"scale={width}:{height}:flags=area,format=gray",
                      "-threads", "1", "-f", "rawvideo", "pipe:1"], timeout=6)
        if len(frame) == width * height:
            frames.append(frame)
    return frames


def _decode_image(path: Path):
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise FileNotFoundError("缺少 Pillow，无法检查图片内容") from exc
    try:
        with Image.open(path, formats=["PNG", "JPEG", "WEBP"]) as image:
            if getattr(image, "n_frames", 1) != 1:
                raise ValueError("仅支持单帧静态图片")
            if image.width * image.height > 64_000_000:
                raise ValueError("图片超过 6400 万像素检查上限")
            oriented = ImageOps.exif_transpose(image)
            # Sample the same opaque canvas used by finish_visual, not hidden
            # RGB values behind transparent pixels.
            rgba = oriented.convert("RGBA")
            gray = Image.new("RGBA", rgba.size, IMAGE_MATTE)
            gray.alpha_composite(rgba)
            sample = gray.convert("L").resize(_SAMPLE_SIZE).tobytes()
            return {"width": oriented.width, "height": oriented.height}, [sample]
    except Image.DecompressionBombError as exc:
        raise ValueError("图片尺寸过大") from exc


def _register(checks, code, status, message, path=None):
    row = {"code": code, "status": status, "message": message}
    if path is not None:
        row["path"] = path
    checks.append(row)


_REPAIRS = {
    "artifact": ("restore_artifact", "检查素材路径、授权和渲染产物，再重跑质检"),
    "integrity": ("recover_bound_artifact", "找回与哈希绑定的产物，或明确替换后重新审核"),
    "media_type": ("select_visual_artifact", "换成受支持的静态图片或视频文件"),
    "decode": ("decode_or_rerender", "检查解码支持和文件完整性，必要时仅重渲该镜"),
    "tool_unavailable": ("verify_local_tools", "安装缺失检查依赖后重查，或先人工核查素材"),
    "resolution": ("check_delivery_size", "检查工作流分辨率。通过画面修复或等比留边达成交付规格"),
    "aspect": ("fix_framing", "核对构图与安全区，必要时用等比留边，避免直接拉伸"),
    "duration": ("check_shot_window", "核对该镜帧窗和剪辑时长，仅修正该镜"),
    "fps": ("check_frame_rate", "核对工作流帧率与剪辑时间基准"),
    "black_frames": ("inspect_black_frames", "检查字幕前后留黑是否有意；否则仅修复该镜"),
    "repeat_or_freeze": ("inspect_motion", "人工查看重复帧是否为有意停顿；必要时换用动作控制方案"),
    "flicker_proxy": ("inspect_lighting", "检查是否为有意闪光；否则从同一场景光照参考重新生成该镜"),
    "discontinuity_proxy": ("inspect_continuity", "核对突变是否为预定切换，否则复用相邻镜头构图或动作锚点"),
}


def _check_samples(checks, label, samples, kind, permit_black, expected_static):
    if not samples:
        return
    means = [fmean(frame) for frame in samples]
    black = sum(sum(p <= 16 for p in data) / len(data) >= 0.96 for data in samples)
    if black and not permit_black:
        status = "failed" if black / len(samples) >= 0.8 else "needs_review"
        _register(checks, "black_frames", status, f"{black}/{len(samples)} 个抽样帧近黑，请核对是否有意", label)
    else:
        _register(checks, "black_frames", "pass", "抽样未发现非预期近黑，或已标记允许留黑", label)
    if kind == "image":
        return
    if len(samples) < 3:
        _register(checks, "sampling", "needs_review", "实际可解码样本不足，未评估冻结或闪烁", label)
        return
    differences = [fmean(abs(a - b) for a, b in zip(prev, cur)) for prev, cur in zip(samples, samples[1:])]
    if not expected_static and sum(d <= 1.25 for d in differences) / len(differences) >= 0.75:
        _register(checks, "repeat_or_freeze", "needs_review", "抽样帧长时间近似相同；可能是冻结或有意停留", label)
    jumps = [curr - prev for prev, curr in zip(means, means[1:])]
    alternating = sum(a * b < 0 and min(abs(a), abs(b)) >= 24 for a, b in zip(jumps, jumps[1:]))
    if len(jumps) >= 3 and alternating >= 2 and alternating / (len(jumps) - 1) >= 0.60:
        _register(checks, "flicker_proxy", "needs_review", "抽样亮度往复跳变（代理指标），不能替代逐帧检查", label)
    # A large sampled change isn't always a defect: action, occlusion, or deliberate cuts.
    if max(differences) >= 65 and len(differences) >= 3:
        _register(checks, "discontinuity_proxy", "needs_review", "镜内相邻抽样帧突变，需确认预定动作或切换", label)


def _check_geometry(checks, label, metadata, qc):
    width, height = metadata["width"], metadata["height"]
    expect_width, expect_height = _positive(qc.get("width")), _positive(qc.get("height"))
    if expect_width or expect_height:
        correct = ((expect_width is None or expect_width == width)
                   and (expect_height is None or expect_height == height))
        _register(checks, "resolution", "pass" if correct else "failed",
                  f"实际 {width}×{height}，交付要求 {qc.get('width') or '不限'}×{qc.get('height') or '不限'}", label)
    expected_aspect = _positive(qc.get("aspect_ratio"))
    if expected_aspect is None and expect_width and expect_height:
        expected_aspect = expect_width / expect_height
    if expected_aspect:
        correct = abs((width / height) / expected_aspect - 1) <= 0.015
        _register(checks, "aspect", "pass" if correct else "failed",
                  f"实际宽高比 {width / height:.3f}，目标 {expected_aspect:.3f}（1.5% 容差）", label)


def _check_timing(checks, label, metadata, timing, shot, qc):
    duration, fps = metadata.get("duration"), metadata.get("fps")
    target_duration = _positive(timing.get("duration")) or _positive(shot.get("duration"))
    fps_target = _positive(timing.get("fps")) or _positive(qc.get("fps"))
    if duration is None:
        _register(checks, "duration", "needs_review", "无法独立确认视频流时长", label)
    elif target_duration is not None:
        tolerance = _nonnegative(qc.get("duration_tolerance"))
        if tolerance is None:
            tolerance = max(0.05, 1.0 / (fps_target or fps or 24))
        correct = abs(duration - target_duration) <= tolerance + 1e-9
        _register(checks, "duration", "pass" if correct else "failed",
                  f"实际 {duration:.3f}s，目标 {target_duration:.3f}s（±{tolerance:.3f}s）", label)
    if fps_target is not None:
        if fps is None:
            _register(checks, "fps", "needs_review", "无法确认帧率", label)
        else:
            correct = abs(fps - fps_target) / fps_target <= 0.003
            _register(checks, "fps", "pass" if correct else "failed",
                      f"实际平均 {fps:.3f}fps，目标 {fps_target:.3f}fps", label)


def _currency(value):
    return value if isinstance(value, str) and _CURRENCY.fullmatch(value) else None


def _known_sum(values):
    values = [x for x in values if x is not None]
    try:
        return math.fsum(values) if values else None
    except OverflowError:
        return None


def _complete_sum(values):
    values = list(values)
    return _known_sum(values) if values and all(v is not None for v in values) else None


def _entry_list(artifacts):
    if isinstance(artifacts, (str, Path, dict)):
        return [artifacts]
    return list(artifacts) if isinstance(artifacts, (list, tuple)) else []


def _observed(entries):
    # Strict actual semantics: missing cost/telemetry is NOT zero.
    rows = [row if isinstance(row, dict) else {} for row in entries]
    costs = defaultdict(list)
    for row in rows:
        value, currency = _nonnegative(row.get("actual_cost")), _currency(row.get("currency"))
        if value is not None and currency:
            costs[currency].append(value)
    attempts = [a if type(a := row.get("attempts")) is int and a >= 0 else None for row in rows]
    wall = [_nonnegative(row.get("wall_seconds")) for row in rows]
    gpu = [_nonnegative(row.get("gpu_seconds")) for row in rows]
    costs_known = sum(len(values) for values in costs.values())
    known_costs = {currency: _known_sum(values) for currency, values in sorted(costs.items())}
    return {"attempts": _complete_sum(attempts),
            "wall_seconds": _complete_sum(wall),
            "gpu_seconds": _complete_sum(gpu),
            "cost_by_currency": known_costs if rows and costs_known == len(rows) else {},
            "observed_subtotal": {
                "attempts": _known_sum(attempts), "wall_seconds": _known_sum(wall),
                "gpu_seconds": _known_sum(gpu), "cost_by_currency": known_costs,
            },
            "artifact_coverage": {"total": len(rows), "attempts": sum(a is not None for a in attempts),
                                  "wall_seconds": sum(v is not None for v in wall),
                                  "gpu_seconds": sum(v is not None for v in gpu),
                                  "cost": costs_known,
                                  "cost_by_currency": {k: len(v) for k, v in costs.items()}}}


def _check_still_contract(checks, label, path, root, metadata, contract):
    from .image_contract import require_canvas

    actual = metadata["width"], metadata["height"]
    expected = contract["canvas"]
    if expected is None:
        _register(checks, "compiled_canvas", "needs_review", "旧图输出链不能证明目标尺寸，须人工核对", label)
    else:
        try:
            require_canvas(actual, expected)
        except ValueError as exc:
            _register(checks, "compiled_canvas", "failed", str(exc), label)
        else:
            _register(checks, "compiled_canvas", "pass", f"已验证目标画布 {actual[0]}×{actual[1]}", label)
    if "repair" in contract:
        from .qwen_visual import verify_repair_pixels
        from .routing import _asset_bytes
        try:
            # Pin immutable source and mask bytes, not names supplied by an old receipt.
            source, mask = (io.BytesIO(_asset_bytes(Path(root).resolve(), asset)) for asset in contract["repair"])
            verify_repair_pixels(path, source, mask)
        except (ValueError, OSError, RuntimeError) as exc:
            _register(checks, "repair_pixels", "failed", str(exc), label)
        else:
            _register(checks, "repair_pixels", "pass", "已核验原尺寸无损 PNG 与黑区 RGB 完全相同", label)


def inspect_shot(project: dict, shot: dict, project_dir, artifacts, route: dict | None = None,
                 *, image_contract: dict | None = None) -> dict:
    """Return JSON-safe QC results without modifying input files. Paths are project-relative."""
    production = project.get("production") or {}
    qc = (production.get("qc") or {}) if isinstance(production, dict) else {}
    qc = qc if isinstance(qc, dict) else {}
    shot_production = shot.get("production") or {}
    shot_qc = (shot_production.get("qc") or {}) if isinstance(shot_production, dict) else {}
    if isinstance(shot_qc, dict):
        qc = {**qc, **shot_qc}
    timing = (route or {}).get("timing") or {}
    estimate = (route or {}).get("estimate") or {}
    checks: list[dict[str, Any]] = []
    materials = []
    entries = _entry_list(artifacts)
    if not entries:
        _register(checks, "artifact", "blocked", "未提供该镜可检查的视觉产物")
    for entry in entries:
        record = entry if isinstance(entry, dict) else {"path": entry}
        try:
            path, label = project_path(project_dir, record.get("path"))
            if not path.is_file() or path.stat().st_size == 0:
                raise ValueError("素材缺失、为空或不是普通文件")
        except (ValueError, OSError) as exc:
            _register(checks, "artifact", "blocked", str(exc) if isinstance(exc, ValueError) else "素材不可读")
            continue
        ext = path.suffix.lower()
        kind = "image" if ext in IMAGE_EXTENSIONS else "video" if ext in VIDEO_FORMATS else None
        if kind is None or record.get("kind") not in (None, kind):
            _register(checks, "media_type", "blocked", "文件格式与声明不符或不受支持", label)
            continue
        expected_hex = record.get("sha256")
        try:
            source_version = _file_version(path)
            digest = sha256_file(path)
        except OSError:
            _register(checks, "artifact", "blocked", "素材目前不可读", label)
            continue
        if expected_hex is not None:
            if not isinstance(expected_hex, str) or not _SHA256.fullmatch(expected_hex.lower()) or expected_hex.lower() != digest:
                _register(checks, "integrity", "blocked", "素材与给定 SHA-256 不一致或指纹格式错误，不再使用此产物", label)
                continue
            _register(checks, "integrity", "pass", "SHA-256 和记录一致", label)
        try:
            if kind == "image":
                metadata, samples = _decode_image(path)
            else:
                metadata = _probe_video(path)
                samples = []
        except FileNotFoundError as exc:
            _register(checks, "tool_unavailable", "blocked", str(exc), label)
            continue
        except (ValueError, OSError, subprocess.TimeoutExpired):
            _register(checks, "decode", "failed", "素材无法解码、格式不受支持，或探测超时", label)
            continue
        _register(checks, "decode", "pass", "已读取画面或视频流信息", label)
        # A verified sampling canvas may be deliberately exported at a different
        # resolution/aspect. Project QC geometry is a *delivery* requirement.
        if not (kind == "image" and image_contract and image_contract.get("stage") == "candidate"
                and image_contract.get("canvas") is not None):
            _check_geometry(checks, label, metadata, qc)
        if kind == "image" and image_contract is not None:
            _check_still_contract(checks, label, path, project_dir, metadata, image_contract)
        if kind == "video":
            _check_timing(checks, label, metadata, timing, shot, qc)
            available_time = _positive(metadata.get("duration"))
            if available_time:
                count = int(min(12, max(3, _positive(qc.get("sample_count")) or 8)))
                try:
                    samples = _sample_video(path, available_time, count)
                    if not samples:
                        _register(checks, "decode", "failed", "未能从视频流解码任何检查帧", label)
                    elif len(samples) < count:
                        _register(checks, "sampling", "needs_review",
                                  f"仅取到 {len(samples)}/{count} 个样本，不能判定全段完整", label)
                except FileNotFoundError as exc:
                    _register(checks, "tool_unavailable", "needs_review", str(exc), label)
                except (ValueError, OSError, subprocess.TimeoutExpired):
                    _register(checks, "decode", "failed", "视频画面取样失败或超时", label)
        try:
            if _file_version(path) != source_version:
                raise OSError("changed")
        except OSError:
            _register(checks, "integrity", "blocked", "素材在检查期间被改动或移除，请重新质检", label)
            continue
        _check_samples(checks, label, samples, kind, qc.get("allow_black") is True,
                       qc.get("expect_static") is True)
        materials.append({"path": label, "kind": kind, "sha256": digest, **metadata,
                          "sample_count": len(samples),
                          "luma_first_sample": round(fmean(samples[0]), 2) if samples else None,
                          "luma_last_sample": round(fmean(samples[-1]), 2) if samples else None})
        _register(checks, "visual_review", "needs_review",
                  "角色身份、手部/解剖、跨镜场景状态、构图与审美须人工确认；未自动评分", label)
        if kind == "video":
            _register(checks, "lip_sync_review", "needs_review",
                      "如该镜有画内对白或演唱，人工复核口型；未做音画同步识别", label)
    states = {c["status"] for c in checks}
    objective_checks = [c for c in checks if c["code"] not in {"visual_review", "lip_sync_review",
                                                               "repeat_or_freeze", "flicker_proxy",
                                                               "discontinuity_proxy"}]
    objective_states = {c["status"] for c in objective_checks}
    authored = isinstance(shot_production, dict) and "continuity" in shot_production
    group = None
    if authored:
        continuity = shot_production["continuity"]
        if isinstance(continuity, dict) and isinstance(continuity.get("group"), str):
            group = continuity["group"].strip() or None
    elif isinstance(shot_production, dict) and isinstance(shot_production.get("continuity_group"), str):
        group = shot_production["continuity_group"]
    return {"schema_version": 1, "shot_id": shot.get("shot_id"),
            "scene_id": shot.get("scene_id") if isinstance(shot.get("scene_id"), str) else None,
            "continuity_group": group,
            **({"continuity_authored": True} if authored else {}),
            "status": next((s for s in ("blocked", "failed", "needs_review") if s in states), "pass"),
            "checks": checks, "artifacts": materials,
            **({"manual_review": manual_review(route, shot, {m["kind"] for m in materials})}
               if route and materials else {}),
            "repair_actions": [{"path": c.get("path"), "check": c["code"], "action": _REPAIRS[c["code"]][0],
                                "suggestion": _REPAIRS[c["code"]][1], "automatic": False}
                               for c in checks if c["status"] != "pass" and c["code"] in _REPAIRS],
            "blocked_reasons": [c["message"] for c in checks if c["status"] == "blocked"],
            "metrics": {
                "objective_status": next((s for s in ("blocked", "failed", "needs_review") if s in objective_states), "pass"),
                "actual": _observed(entries),
                "estimated": {"wall_seconds": _nonnegative(estimate.get("wall_seconds")),
                              "gpu_seconds": _nonnegative(estimate.get("gpu_seconds")),
                              "cost": _nonnegative(estimate.get("cost")),
                              "currency": _currency(estimate.get("currency")),
                              "basis": estimate.get("basis") if isinstance(estimate.get("basis"), str) else None},
            }}


def _costs(rows):
    currencies = defaultdict(list)
    for row in rows:
        for currency, value in row.items():
            if _currency(currency) and _nonnegative(value) is not None:
                currencies[currency].append(value)
    return {k: _known_sum(v) for k, v in sorted(currencies.items())}


def _continuity_flags(results):
    flags = []
    for prev, current in zip(results, results[1:]):
        if not prev["artifacts"] or not current["artifacts"] or any(
                r["status"] in ("blocked", "failed") for r in (prev, current)):
            continue
        # Only compare cuts whose scene/group was explicitly declared. Do not
        # infer action continuity or reject a valid camera/light change.
        group_prev, group_now = prev.get("continuity_group"), current.get("continuity_group")
        same_scene = prev.get("scene_id") and prev.get("scene_id") == current.get("scene_id")
        if prev.get("continuity_authored") or current.get("continuity_authored"):
            compare = bool(prev.get("continuity_authored") and current.get("continuity_authored")
                           and group_prev and group_prev == group_now)
        elif group_prev or group_now:
            compare = bool(group_prev and group_prev == group_now)
        else:
            compare = bool(same_scene)
        if not compare:
            continue
        a = prev["artifacts"][-1].get("luma_last_sample")
        b = current["artifacts"][-1].get("luma_first_sample")
        if a is None or b is None or abs(a - b) < 50:
            continue
        flags.append({"code": "cross_shot_luma_proxy", "status": "needs_review",
                      "from_shot": prev["shot_id"], "to_shot": current["shot_id"],
                      "sample_luma_difference": round(abs(a - b), 2),
                      "suggestion": "相邻同场镜头的样本亮度差较大；人工核对是否预定光照变化，必要时统一调色"})
    return flags


def summarize_qc(results, *, finished_seconds=None) -> dict:
    """Aggregate observed values and estimates separately; unreported costs remain unknown."""
    results = list(results)
    n = len(results)
    statuses = Counter(r["status"] for r in results)
    objective = Counter(r["metrics"]["objective_status"] for r in results)
    observed = [r["metrics"]["actual"] for r in results]
    estimates = [r["metrics"]["estimated"] for r in results]
    actual_fields = ("attempts", "wall_seconds", "gpu_seconds")
    estimated_fields = ("wall_seconds", "gpu_seconds")
    actual_costs = [row.get("cost_by_currency") or {} for row in observed]
    estimated_costs = [{currency: value} if (currency := _currency(row.get("currency"))) and
                       (value := _nonnegative(row.get("cost"))) is not None else {} for row in estimates]
    actual = {key: _complete_sum(row.get(key) for row in observed) for key in actual_fields}
    actual["cost_by_currency"] = _costs(actual_costs) if n and all(actual_costs) else None
    estimated = {key: _complete_sum(row.get(key) for row in estimates) for key in estimated_fields}
    estimated["cost_by_currency"] = _costs(estimated_costs) if n and all(estimated_costs) else None
    actual_seen_costs = [row.get("cost_by_currency") or
                         row.get("observed_subtotal", {}).get("cost_by_currency", {}) for row in observed]
    subtotals = {
        "actual": {key: _known_sum(row.get(key) if row.get(key) is not None else
                                   row.get("observed_subtotal", {}).get(key) for row in observed)
                   for key in actual_fields},
        "estimated": {key: _known_sum(row.get(key) for row in estimates) for key in estimated_fields},
    }
    subtotals["actual"]["cost_by_currency"] = _costs(actual_seen_costs)
    subtotals["estimated"]["cost_by_currency"] = _costs(estimated_costs)
    def cost_coverage(rows):
        count = Counter(currency for row in rows for currency in row)
        return dict(sorted(count.items()))
    seconds = _positive(finished_seconds)
    per_minute = None
    if seconds is not None:
        def normalize(value):
            return _nonnegative(value / seconds * 60) if value is not None else None
        per_minute = {
            "actual_wall_seconds": normalize(actual["wall_seconds"]),
            "actual_gpu_seconds": normalize(actual["gpu_seconds"]),
            "actual_cost_by_currency": ({k: normalize(v) for k, v in actual["cost_by_currency"].items()}
                                        if actual["cost_by_currency"] is not None else None),
            "estimated_gpu_seconds": normalize(estimated["gpu_seconds"]),
            "estimated_cost_by_currency": ({k: normalize(v) for k, v in estimated["cost_by_currency"].items()}
                                           if estimated["cost_by_currency"] is not None else None),
        }
    return {"schema_version": 1, "shots": n, "statuses": dict(statuses), "objective_statuses": dict(objective),
            "objective_pass_rate": objective["pass"] / n if n else None,
            "release_pass_rate": statuses["pass"] / n if n else None,
            "totals": {"actual": actual, "estimated": estimated},
            "observed_subtotals": subtotals,
            "coverage": {"total_shots": n,
                         # Complete per-shot measurements, not merely some
                         # telemetry; the separate observed coverage counts
                         # incomplete artifact measurements as observations.
                         "actual": {key: sum(row.get(key) is not None for row in observed)
                                    for key in actual_fields} |
                                   {"cost": sum(bool(row) for row in actual_costs),
                                    "cost_by_currency": cost_coverage(actual_costs)},
                         "actual_observed": {
                             key: sum(row.get(key) is not None or
                                      row.get("observed_subtotal", {}).get(key) is not None
                                      for row in observed) for key in actual_fields
                         } | {"cost": sum(bool(row) for row in actual_seen_costs),
                              "cost_by_currency": cost_coverage(actual_seen_costs)},
                         "estimated": {key: sum(row.get(key) is not None for row in estimates)
                                       for key in estimated_fields} |
                                      {"cost": sum(bool(row) for row in estimated_costs),
                                       "cost_by_currency": cost_coverage(estimated_costs)}},
            "finished_seconds": seconds, "per_finished_minute": per_minute,
            "continuity_flags": _continuity_flags(results)}
