"""Composite a pinned silent plate through a fixed full-canvas matte into a new review copy."""
from pathlib import Path
import shutil
import tempfile
from PIL import Image

from ai_studio.core.media.publication import publish_tree
from ai_studio.core.asset_tasks.ledger import storage
from . import mouth_repair as rgb, pipeline as p
from .video_commands import _approved_video


def _mask(path, size):
    if path.suffix.lower() != ".png":
        raise p.Blocked("需提供灰度 PNG 遮罩")
    with Image.open(path, formats=["PNG"]) as image:
        if (image.mode != "L" or image.size != size or getattr(image, "n_frames", 1) != 1
                or image.getexif().get(274, 1) != 1):
            raise p.Blocked("遮罩须为同尺寸、正向的单帧灰度 PNG")
        if image.getextrema()[0] != 0 or not image.getbbox():
            raise p.Blocked("遮罩须同时包含保留区和合成区")
        return image.copy(), list(image.getbbox())


def _recipe(root, project, row, candidate, overlay, mask, start, end):
    if project["production"].get("kind") != "comic":
        raise p.Blocked("分层合成仅适用于漫剧候选")
    source, pin = rgb._candidate(root, candidate)
    plate, plate_pin = rgb._pinned(root, overlay)
    matte, matte_pin = rgb._pinned(root, mask)
    paths = source, plate, matte
    if any(path.stat().st_nlink != 1 for path in paths) or pin["sha256"] == plate_pin["sha256"]:
        raise p.Blocked("需要独立的不同素材文件")
    info = rgb._probe(source)
    if rgb._alignment(info) != rgb._alignment(rgb._probe(plate, silent=True)):
        raise p.Blocked("底片与图层须同分辨率、帧率及帧数")
    limit = min(info["frames"], row["route"]["timing"]["frames"])
    if not (type(start) is type(end) is int and 0 <= start < end <= limit):
        raise p.Blocked("无效的镜内帧区间")
    _, box = _mask(matte, (info["width"], info["height"]))
    recipe = {"schema_version": 1, "kind": "fixed-matte", "candidate": pin, "overlay": plate_pin,
              "mask": matte_pin, "start_frame": start, "end_frame": end, "mask_bbox": box, "source": info}
    return recipe, paths


def _encode_preview(work, source):
    width, height, count, fps = rgb._alignment(source)
    preview = work / "preview.mp4"
    try:
        rgb._run([rgb.ffmpeg_bin(), "-nostdin", "-v", "error", "-xerror", "-n",
                  "-protocol_whitelist", "file", "-f", "rawvideo", "-pix_fmt", "rgb24",
                  "-video_size", f"{width}x{height}", "-framerate", fps, "-i", str(work / "comp.rgb"),
                  "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1",
                  "-filter_threads", "1", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                  "-c:v", "libx264", "-threads", "1", "-preset", "fast", "-crf", "23",
                  "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", str(preview)], timeout=120)
        info = rgb._probe(preview, silent=True)
        if (info["codec"] != "h264"
                or rgb._alignment(info) != (width + width % 2, height + height % 2, count, fps)):
            raise ValueError("预览视频未通过帧数、帧率及画幅校验")
    except rgb._ERRORS as exc:
        raise p.Blocked(f"分层预览生成失败：{exc}") from exc
    return preview


def _publish_bundle(root, base, result, preview, proof, guard):
    """Install all three files at once; a failed write cannot strand a partial bundle."""
    packaged = result.parent / "publication"
    packaged.mkdir()
    result.rename(packaged / "candidate.mkv")
    preview.rename(packaged / "preview.mp4")
    stage = packaged.relative_to(root).as_posix()
    storage.publish(root, f"{stage}/apply.json", p._bytes(proof))
    parent_rel, _ = base.rsplit("/", 1)
    parent = storage.checked(root, parent_rel + "/_probe", mkdir=True).parent
    destination = storage.directory(root, base)
    info = parent.stat()
    files = [f"{stage}/{name}" for name in ("candidate.mkv", "preview.mp4", "apply.json")]
    versions = [storage.version(root, rel) for rel in files]
    def check_bundle():
        guard()
        now = storage.directory(root, parent_rel).stat()
        if ((info.st_dev, info.st_ino) != (now.st_dev, now.st_ino)
                or [storage.version(root, rel) for rel in files] != versions
                or storage.directory(root, base).exists()):
            raise p.Blocked("分层输出目录、暂存文件或登记已变更，不覆盖")

    publish_tree(packaged, destination, guard=check_bundle)


def layer(project_dir, sid, aid, overlay, mask, start, end, *, layer_id=None):
    root = storage.root_path(project_dir)
    from .layer_candidates import apply_receipt, output_base

    try:
        _, project, plan, row, candidate = _approved_video(root, sid, aid)
        inputs = overlay, mask, start, end
        recipe, paths = _recipe(root, project, row, candidate, *inputs)
        digest = p._sha(p._bytes(recipe))
        if layer_id is None:
            return dict(recipe, status="planned", layer_id=digest)
        if digest != layer_id:
            raise p.Blocked("图层方案已变化，请重新检查")
        base = output_base(sid, digest)
        rel = f"{base}/candidate.mkv"
        if storage.directory(root, base).exists():
            raise p.Blocked("分层候选已存在，不覆盖")
        w, h, frames, _ = rgb._alignment(recipe["source"])
        if shutil.disk_usage(root).free < w*h*frames*12 + sum(f.stat().st_size for f in paths) + (64 << 20):
            raise p.Blocked("无损合成暂存空间不足")
        with tempfile.TemporaryDirectory(dir=root, prefix=".layer-") as temp:
            work = Path(temp)
            copies = [work / f"{i}{path.suffix.lower()}" for i, path in enumerate(paths)]
            for src, dst, key in zip(paths, copies, ("candidate", "overlay", "mask")):
                rgb._snapshot(src, dst, recipe[key])
            result, decoded = rgb.composite_verified(work, recipe, copies, _mask)
            preview_path = _encode_preview(work, recipe["source"])
            file_sha = p._file_sha(result)
            artifact = {"path": rel, "sha256": file_sha, "kind": "video"}
            preview = {"path": f"{base}/preview.mp4", "sha256": p._file_sha(preview_path), "kind": "video"}
            proof = apply_receipt(root, recipe, artifact, decoded, candidate, preview=preview)

            def guard():
                _, fresh, current, target, original = _approved_video(root, sid, aid)
                if ((fresh, current, target, original) != (project, plan, row, candidate)
                        or _recipe(root, fresh, target, original, *inputs) != (recipe, paths)
                        or apply_receipt(root, recipe, artifact, decoded, original, preview=preview) != proof):
                    raise p.Blocked("合成期间选片、审批或图层已变化")

            _publish_bundle(root, base, result, preview_path, proof, guard)
        return {"status": "created", "layer_id": digest, "recipe": recipe, "audio_streams": 0,
                "decoded_rgb_sha256": decoded, "manual_review_required": True, "promoted": False,
                "artifact": artifact, "preview": preview}
    except rgb._ERRORS as exc:
        raise p.Blocked(str(exc)) from exc
