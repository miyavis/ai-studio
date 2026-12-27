"""Composite a pinned silent plate through a fixed full-canvas matte into a new review copy."""
from pathlib import Path
import shutil
import tempfile
from PIL import Image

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


def _recipe(root, sid, aid, overlay, mask, start, end):
    _, project, _, row, candidate = _approved_video(root, sid, aid)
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


def layer(project_dir, sid, aid, overlay, mask, start, end, *, layer_id=None):
    root = storage.root_path(project_dir)
    args = root, sid, aid, overlay, mask, start, end
    try:
        recipe, paths = _recipe(*args)
        digest = p._sha(p._bytes(recipe))
        if layer_id is None:
            return dict(recipe, status="planned", layer_id=digest)
        if digest != layer_id:
            raise p.Blocked("图层方案已变化，请重新检查")
        rel = f"output/production/layers/{sid}/{digest}/candidate.mkv"
        if storage.checked(root, rel).exists():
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
            file_sha = p._file_sha(result)

            def guard():
                if _recipe(*args) != (recipe, paths):
                    raise p.Blocked("合成期间选片、审批或图层已变化")

            rgb._publish(root, rel, result, guard)
        return {"status": "created", "layer_id": digest, "recipe": recipe, "audio_streams": 0,
                "decoded_rgb_sha256": decoded, "manual_review_required": True, "promoted": False,
                "artifact": {"path": rel, "sha256": file_sha, "kind": "video"}}
    except rgb._ERRORS as exc:
        raise p.Blocked(str(exc)) from exc
