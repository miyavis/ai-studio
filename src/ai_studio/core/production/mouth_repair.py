"""Explicit, lossless mouth-region compositing of existing approved visual material.

No model inference, automatic mouth localization, audio synthesis or audio output.
"""
from __future__ import annotations

from contextlib import nullcontext
import copy
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from PIL import Image

from ai_studio.core.media.publication import publish_file
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from .qc import VIDEO_FORMATS, _file_version, project_path, sha256_file

_HASH = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[0-9a-f]{32}\Z")
_MAX_INPUT = 256 << 20
_MAX_RGB = 768 << 20
_MAX_SECONDS = 20
_MAX_FRAMES = 480
_PIXELS = {"yuv420p", "yuv422p", "yuv444p", "yuvj420p", "yuvj422p", "yuvj444p",
           "gbrp", "rgb24", "bgr24", "bgr0", "rgb0", "gray"}


def _match(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _checked(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("不接受符号链接、目录联接或重解析点")
    return info


def _pinned(root, spec, *, approval=True):
    if not isinstance(spec, dict) or not _match(_HASH, spec.get("sha256")):
        raise ValueError("素材必须有已核对的 SHA-256")
    if approval and (set(spec) != {"path", "sha256", "approved"} or spec["approved"] is not True):
        raise ValueError("补丁及嘴部遮罩必须分别明确批准并锁定 SHA-256")
    path, rel = project_path(root, spec.get("path"))
    cursor = root
    for part in path.relative_to(root).parts:
        cursor = cursor / part
        info = _checked(cursor)
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_INPUT:
        raise ValueError("素材必须是非空普通文件且不超过 256 MiB")
    before = _file_version(path)
    if sha256_file(path) != spec["sha256"] or _file_version(path) != before:
        raise ValueError("素材有变更或与批准的 SHA-256 不符")
    return path, {"path": rel, "sha256": spec["sha256"]}


def _candidate(root, candidate):
    if not isinstance(candidate, dict) or candidate.get("status") != "rendered":
        raise ValueError("源片段须是当前审批方案内的已渲染候选")
    keys = ("plan_id", "route_id", "attempt_id", "render_id")
    pin = {k: candidate.get(k) for k in keys}
    sid = candidate.get("shot_id")
    if type(sid) is not int or sid <= 0 or not all(_match(_HASH if i < 2 else _ID, pin[k])
                                                  for i, k in enumerate(keys)):
        raise ValueError("候选审批、路线、镜号或尝试编号无效")
    artifact = candidate.get("artifact")
    if not isinstance(artifact, dict) or artifact.get("kind") != "video":
        raise ValueError("只有视频候选支持局部口型合成")
    path, source = _pinned(root, artifact, approval=False)
    if path.parent != root / "output" / "production" / "candidates" / str(sid) / pin["render_id"] or path.stem != "candidate":
        raise ValueError("候选路径与当前渲染记录不符")
    return path, {**pin, **source, "shot_id": sid}


def _run(args, *, stdout=subprocess.PIPE, timeout=30):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.PIPE,
                            check=False, timeout=timeout)
    if result.returncode:
        raise ValueError("本地媒体探测、解码或无损编码失败")
    return result.stdout


def _input(path):
    demuxer = VIDEO_FORMATS.get(path.suffix.lower())
    if demuxer is None:
        raise ValueError("视频仅支持显式本地 MP4、MOV、MKV、WebM 容器")
    return ["-protocol_whitelist", "file", "-f", demuxer, "-i", str(path)]


def _probe(path, *, silent=False):
    probe = ffprobe_bin()
    if not probe or not ffmpeg_bin():
        raise ValueError("需要本地 FFmpeg 与 ffprobe")
    common = [probe, "-v", "error", *_input(path)]
    meta = json.loads(_run([*common, "-show_entries",
                           "format=duration:stream=codec_name,codec_type,width,height,pix_fmt,"
                           "sample_aspect_ratio,avg_frame_rate,time_base:stream_disposition=attached_pic"
                           ":stream_side_data=rotation:stream_tags=rotate", "-of", "json"]))
    streams = meta.get("streams", [])
    videos = [s for s in streams if s.get("codec_type") == "video"]
    if len(videos) != 1 or any(s.get("codec_type") not in {"video", "audio"} for s in streams):
        raise ValueError("输入必须恰有一条视频流，不接受字幕、数据或其他流")
    if silent and len(streams) != 1:
        raise ValueError("已批准口型补丁及输出必须是无音轨的单一视频流")
    v = videos[0]
    if v.get("disposition", {}).get("attached_pic") or any(
        float(s.get("rotation", 0)) != 0 for s in v.get("side_data_list", [])
    ) or float(v.get("tags", {}).get("rotate", 0)) != 0:
        raise ValueError("不接受封面视频流或旋转元数据，先归一化图片方向")
    if v.get("pix_fmt") not in _PIXELS or v.get("sample_aspect_ratio") not in (None, "N/A", "0:1", "1:1"):
        raise ValueError("只支持方形像素、无透明通道的 8 位常用像素格式")
    w, h = v["width"], v["height"]
    rate, time_base = Fraction(v["avg_frame_rate"]), Fraction(v["time_base"])
    duration = Fraction(meta["format"]["duration"])
    if not (16 <= w <= 1920 and 16 <= h <= 1920 and 1 <= rate <= 60
            and 0 < time_base <= Fraction(1, 100) and 0 < duration <= _MAX_SECONDS):
        raise ValueError("只支持短镜头（不超过 20 秒、16–1920 像素、1–60 FPS）")
    frames = json.loads(_run([*common, "-select_streams", "v:0", "-show_frames",
                             "-show_entries", "frame=best_effort_timestamp,width,height,pix_fmt",
                             "-of", "json"])).get("frames", [])
    if (not 2 <= len(frames) <= _MAX_FRAMES or len(frames) / rate > _MAX_SECONDS
            or w * h * len(frames) * 3 > _MAX_RGB):
        raise ValueError("镜头帧数或解码后的体积超出局部修复上限")
    for i, frame in enumerate(frames):
        pts = int(frame["best_effort_timestamp"])
        # Matroska millisecond ticks, for example, round 24 FPS timestamps.
        # Allow only nearest-tick rounding, never a slipped or duplicate frame.
        if (abs(pts * time_base - Fraction(i, 1) / rate) > time_base / 2
                or (frame["width"], frame["height"], frame["pix_fmt"]) != (w, h, v["pix_fmt"])):
            raise ValueError("视频须从零起始且固定帧率、画幅及像素格式")
    return {"width": w, "height": h, "frames": len(frames), "fps": str(rate),
            "codec": v["codec_name"], "audio_streams": len(streams) - 1}


def _alignment(info):
    return tuple(info[k] for k in ("width", "height", "frames", "fps"))


def _matte(path, size):
    if path.suffix.lower() != ".png":
        raise ValueError("嘴部遮罩必须是灰度 PNG")
    with Image.open(path, formats=["PNG"]) as image:
        if image.mode != "L" or image.size != size or getattr(image, "n_frames", 1) != 1:
            raise ValueError("遮罩必须是同画幅的单帧 8 位灰度 PNG")
        if image.getexif().get(274, 1) != 1:
            raise ValueError("遮罩必须先转正像素，不接受未应用的 EXIF 方位")
        matte = image.copy()
    box = matte.getbbox()
    w, h = size
    if not box:
        raise ValueError("嘴部遮罩为空")
    left, top, right, bottom = box
    if left == 0 or top == 0 or right == w or bottom == h or (right - left) * (bottom - top) * 8 > w * h:
        raise ValueError("遮罩非零区域外接框不得碰边或超过画幅的 12.5%")
    return matte, list(box)


def _with_lip_review(recipe, review):
    if review is None:
        return
    from .pipeline import _bytes, _sha

    if (not isinstance(review, dict)
            or set(review) != {"lip_review_scope", "lip_scope_id", "lip_review_evidence",
                               "lip_review_id", "human_confirmed_defect"}
            or review["human_confirmed_defect"] is not True):
        raise ValueError("口型修复需要显式人工确认缺陷与当前质检证据")
    scope = review["lip_review_scope"]
    candidate = recipe["candidate"]
    evidence = review["lip_review_evidence"]
    if (not isinstance(scope, dict) or _sha(_bytes(scope)) != review["lip_scope_id"]
            or not isinstance(evidence, dict) or evidence.get("lip_scope_id") != review["lip_scope_id"]
            or _sha(_bytes(evidence)) != review["lip_review_id"]
            or any(scope.get(k) != candidate[k] for k in ("plan_id", "route_id", "shot_id", "attempt_id"))
            or scope.get("video") != {k: candidate[k] for k in ("path", "sha256")}):
        raise ValueError("口型质检证据不属于待修复的当前候选")
    recipe["lip_review"] = copy.deepcopy(review)


def _describe(root, candidate, patch, mask, start, end, lip_review=None):
    source, source_pin = _candidate(root, candidate)
    change, patch_pin = _pinned(root, patch)
    matte_path, mask_pin = _pinned(root, mask)
    if os.path.samefile(source, change):
        raise ValueError("口型补丁不能使用源候选本身")
    src = _probe(source)
    fix = _probe(change, silent=True)
    if _alignment(src) != _alignment(fix):
        raise ValueError("口型补丁必须与原片全长对齐，尺寸、帧率与帧数完全一致")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= src["frames"]:
        raise ValueError("必须显式审批有效的半开帧区间 [start_frame, end_frame)")
    _, box = _matte(matte_path, (src["width"], src["height"]))
    # The probe/matte observations must still belong to the pinned bytes.
    for item, expected in ((source, source_pin), (change, patch_pin), (matte_path, mask_pin)):
        if sha256_file(item) != expected["sha256"]:
            raise ValueError("预检过程中素材已变更，须重新审批")
    recipe = {"schema_version": 1, "kind": "approved_mouth_patch_composite", "candidate": source_pin,
              "patch": patch_pin, "mask": mask_pin, "start_frame": start, "end_frame": end,
              "mask_bbox": box, "source": src, "patch_video": fix,
              "output_video": "FFV1 RGB lossless, no audio", "automatic": False,
              "review": "仅限人工核对过的固定嘴部区域和帧区间；不追踪移动的脸，不判断语音口型或生成补丁。"}
    _with_lip_review(recipe, lip_review)
    recipe_id = hashlib.sha256(json.dumps(recipe, ensure_ascii=False, sort_keys=True,
                                          separators=(",", ":")).encode("utf-8")).hexdigest()
    return {**recipe, "repair_id": recipe_id, "status": "ready"}, (source, change, matte_path)


_ERRORS = (ValueError, OSError, RuntimeError, TypeError, KeyError, OverflowError, ZeroDivisionError,
           subprocess.TimeoutExpired, Image.DecompressionBombError)


def _blocked(error):
    return {"status": "blocked", "automatic": False, "blocked_reasons": [str(error)]}


def plan_mouth_repair(project_dir, candidate, patch, mask, *, start_frame=None, end_frame=None, lip_review=None):
    """Read-only review recipe for an authenticated rendered candidate and approved assets."""
    try:
        return _describe(Path(project_dir).resolve(strict=True), candidate, patch, mask, start_frame, end_frame, lip_review)[0]
    except _ERRORS as exc:
        return _blocked(exc)


def _snapshot(src, dst, pin):
    before = _file_version(src)
    remaining = _MAX_INPUT
    digest = hashlib.sha256()
    with src.open("rb") as source, dst.open("xb") as copied:
        while data := source.read(1024 * 1024):
            remaining -= len(data)
            if remaining < 0:
                raise ValueError("复制时发现素材超出大小上限")
            digest.update(data)
            copied.write(data)
    if digest.hexdigest() != pin["sha256"] or _file_version(src) != before:
        raise ValueError("复制时素材已变化，未生成候选")


def _decode_args(path, count):
    return [ffmpeg_bin(), "-nostdin", "-v", "error", "-xerror", "-noautorotate", *_input(path),
            "-map", "0:v:0", "-an", "-sn", "-dn", "-fps_mode", "passthrough",
            "-frames:v", str(count + 1), "-pix_fmt", "rgb24", "-threads", "1", "-c:v", "rawvideo"]


def _compose(stage, plan, inputs):
    return composite_verified(stage, plan, inputs, _matte)


def composite_pixels(stage, plan, inputs, read_matte, *, merged=None):
    """Recompute the exact edit pixels, optionally staging them for lossless encoding."""
    width, height, count, _ = _alignment(plan["source"])
    frame_bytes = width * height * 3
    for i, path in enumerate(inputs[:2]):
        raw = stage / f"{i}.rgb"
        with raw.open("xb") as out:
            _run([*_decode_args(path, count), "-f", "rawvideo", "pipe:1"], stdout=out, timeout=120)
        if raw.stat().st_size != frame_bytes * count:
            raise ValueError("实际解码帧数或字节数与已审核的片段不符")
    matte, box = read_matte(inputs[2], (width, height))
    if box != plan["mask_bbox"]:
        raise ValueError("遮罩与已审核的位置不一致")
    digest = hashlib.sha256()
    any_change = False
    target = merged.open("xb") if merged is not None else nullcontext()
    with target as out, (stage / "0.rgb").open("rb") as a, (stage / "1.rgb").open("rb") as b:
        for i in range(count):
            base, fix = a.read(frame_bytes), b.read(frame_bytes)
            if plan["start_frame"] <= i < plan["end_frame"]:
                size = (width, height)
                frame = Image.composite(Image.frombytes("RGB", size, fix),
                                        Image.frombytes("RGB", size, base), matte).tobytes()
                any_change |= frame != base
            else:
                frame = base
            digest.update(frame)
            if out is not None:
                out.write(frame)
    if not any_change:
        raise ValueError("审核区域与帧区间内没有任何实际像素变化")
    return digest.hexdigest()


def composite_verified(stage, plan, inputs, read_matte):
    """Encode the bounded RGB composition and verify its decoded bytes."""
    src = plan["source"]
    width, height, count, fps = _alignment(src)
    merged = stage / "comp.rgb"
    expected = composite_pixels(stage, plan, inputs, read_matte, merged=merged)
    result = stage / "verified.mkv"
    _run([ffmpeg_bin(), "-nostdin", "-v", "error", "-xerror", "-n", "-protocol_whitelist", "file",
          "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size", f"{width}x{height}", "-framerate", fps,
          "-i", str(merged), "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1",
          "-c:v", "ffv1", "-pix_fmt", "bgr0", "-threads", "1", "-f", "matroska", str(result)], timeout=120)
    out = _probe(result, silent=True)
    decoded = _run([*_decode_args(result, count), "-f", "hash", "-hash", "sha256", "pipe:1"], timeout=120)
    if out["codec"] != "ffv1" or _alignment(out) != _alignment(src) or decoded.strip() != f"SHA256={expected}".encode():
        raise ValueError("无损输出未通过独立解码的逐像素或时序校验")
    return result, expected


def _publish(root, relative, result, guard, digest):
    dst, _ = project_path(root, relative)
    current = root
    directories = []
    created = []

    def check_directories(entries):
        for path, identity in entries:
            info = _checked(path)
            if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != identity:
                raise ValueError("输出目录在发布前发生变更")

    try:
        for segment in dst.parent.relative_to(root).parts:
            current = current / segment
            try:
                current.mkdir()
                fresh = True
            except FileExistsError:
                fresh = False
            info = _checked(current)
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("输出必须位于普通目录")
            directories.append((current, (info.st_dev, info.st_ino)))
            if fresh:
                created.append(current)
        # Recheck after final directory preparation, not just before the lengthy hashes.
        def final_check():
            guard()
            check_directories(directories)

        try:
            publish_file(result, dst, digest, guard=final_check)
        except FileExistsError as exc:
            raise ValueError("已存在此已验证的修复候选，拒绝覆盖") from exc
    except Exception:
        # Remove only this call's still-identical, empty directories; never recurse.
        for path in reversed(created):
            try:
                check_directories([(p, identity) for p, identity in directories
                                   if p == path or p in path.parents])
                path.rmdir()
            except (OSError, ValueError):
                pass
        raise


def _source_version(root, path):
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        _checked(current)
    return _file_version(path)


def apply_mouth_repair(project_dir, candidate, patch, mask, *, expected_repair_id,
                       start_frame=None, end_frame=None, validate_current=None, lip_review=None):
    """Explicitly apply a reviewed recipe; never invoke models or overwrite a source."""
    try:
        def guard():
            if validate_current is not None and validate_current() is False:
                raise ValueError("当前渲染批准已失效")

        if not _match(_HASH, expected_repair_id):
            raise ValueError("须提供已明确审核的 repair_id")
        root = Path(project_dir).resolve(strict=True)
        guard()
        plan, paths = _describe(root, candidate, patch, mask, start_frame, end_frame, lip_review)
        if plan["repair_id"] != expected_repair_id:
            raise ValueError("repair_id 与当前审核过的素材或帧区间不一致")
        relative = f"output/production/mouth_repairs/{plan['candidate']['shot_id']}/{expected_repair_id}/candidate.mkv"
        target, _ = project_path(root, relative)
        if os.path.lexists(target):
            raise ValueError("已存在此已验证的修复候选，拒绝覆盖")
        pins = (plan["candidate"], plan["patch"], plan["mask"])
        size = plan["source"]["frames"] * plan["source"]["width"] * plan["source"]["height"] * 3
        if shutil.disk_usage(root).free < size * 4 + sum(p.stat().st_size for p in paths) + (64 << 20):
            raise ValueError("可用磁盘空间不足以安全暂存无损合成数据")
        with tempfile.TemporaryDirectory(prefix=".mouth-repair-", dir=root) as temporary:
            stage = Path(temporary)
            copied = tuple(stage / (str(i) + path.suffix.lower()) for i, path in enumerate(paths))
            for path, dst, pin in zip(paths, copied, pins):
                _snapshot(path, dst, pin)
            result, decoded_sha = _compose(stage, plan, copied)
            digest = sha256_file(result)
            guard()
            versions = tuple(_source_version(root, path) for path in paths)
            approved_specs = copy.deepcopy((candidate, patch, mask))
            current = (_candidate(root, candidate), _pinned(root, patch), _pinned(root, mask))
            if any(pair[0] != path or pair[1] != pin for pair, path, pin in zip(current, paths, pins)):
                raise ValueError("候选、补丁或遮罩批准失效")

            def publication_guard():
                guard()
                # The exact pinned bytes were hashed and staged. Detect changes around
                # that hash pass and the potentially state-changing approval callback.
                if ((candidate, patch, mask) != approved_specs
                        or tuple(_source_version(root, path) for path in paths) != versions):
                    raise ValueError("最终发布检查时批准素材发生变更")

            publication_guard()
            _publish(root, relative, result, publication_guard, digest)
        outcome = {**plan, "artifact": {"path": relative, "sha256": digest, "kind": "video"},
                   "verification": {"decoded_rgb_sha256": decoded_sha, "outside_mask": "unchanged",
                                    "outside_interval": "unchanged", "audio_streams": 0}}
        if lip_review is not None:
            outcome["post_repair_review"] = {
                "status": "needs_review", "video_sha256": digest, "lip_review_id": lip_review["lip_review_id"],
                "audio": plan["lip_review"]["lip_review_scope"]["audio"],
                "reason": "仅通过像素和时序技术校验；须用原批准音轨与修复画面复核，不自动替换正式镜头。",
            }
        return outcome
    except _ERRORS as exc:
        return _blocked(exc)
