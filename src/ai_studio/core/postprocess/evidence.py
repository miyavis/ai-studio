"""Verify independent director export evidence and local source identity."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.project import decision as delegation
from ai_studio.core.production.director_phase import DIRECTOR_DIR, _approved_review
from ai_studio.core.production.pipeline import _bytes, _sha

MAX_SOURCE_BYTES = 8 * 1024 ** 3
MAX_SECONDS = 3600
EXPORTS = f"{DIRECTOR_DIR}/exports"


def fingerprint(root, rel, *, copy_to=None):
    path = storage.checked(root, rel)
    before = storage.version(root, rel)
    if path.stat().st_nlink != 1 or not 0 < before[2] <= MAX_SOURCE_BYTES:
        raise ValueError("源成片须为独立文件且不超过 8 GiB")
    h = hashlib.sha256()
    count = 0
    with storage.verified_read(root, rel, before, single_link=True,
                               open_message="源成片在打开时发生变化",
                               read_message="源成片在核验或复制期间发生变化") as stream:
        while block := stream.read(1 << 20):
            count += len(block)
            if count > MAX_SOURCE_BYTES:
                raise ValueError("源成片超过 8 GiB")
            h.update(block)
            if copy_to is not None:
                copy_to.write(block)
    if count != before[2] or storage.version(root, rel) != before:
        raise ValueError("源成片在核验或复制期间发生变化")
    return h.hexdigest()


def verify_sidecars(root, export_id, record):
    """Validate exact approved document paths and bytes, including empty subtitles."""
    if "sidecar_sha256" not in record:
        return  # Historical masters remain readable; not valid for new reconciliation.
    hashes = record["sidecar_sha256"]
    if not isinstance(hashes, dict):
        raise ValueError("invalid subtitle binding")
    for name in hashes:
        if storage.relative(name) != name or "/" in name or name == "export.json":
            raise ValueError("invalid subtitle filename")
    expected = {name:f"{EXPORTS}/{export_id}/{name}" for name in hashes}
    if record.get("sidecars") != expected:
        raise ValueError("subtitle paths differ from approved export")
    for name, rel in expected.items():
        before = storage.version(root, rel)
        if not 0 <= before[2] <= 16 << 20:
            raise ValueError("subtitle exceeds size limit")
        with storage.verified_read(root, rel, before, single_link=True) as stream:
            data = stream.read(before[2] + 1)
        if len(data) != before[2] or _sha(data) != hashes[name]:
            raise ValueError("subtitle differs from approved bytes")


def export_record(root, export_id, *, editorial_context=None, reserve=None):
    storage.ident(export_id, 64, "director export ID")
    record = storage.document(root, f"{EXPORTS}/{export_id}/export.json")
    body = {k: v for k,v in record.items() if k not in {"sha256", "sidecars", "status", "export_id"}}
    if _sha(_bytes(body)) != export_id or record.get("export_id", export_id) != export_id:
        raise ValueError("导演交付证据与版本标识不一致")
    binding = {k: v for k, v in body.items() if k not in {"decision", "decision_ref"}}
    fields = delegation.check_approval_fields(root, record, binding, "select_final",
                                              "explicit-human-video-selection")
    if body != binding | fields:
        raise ValueError("导演交付决策凭据与授权不一致")
    rel = storage.relative(record["destination"])
    parts = rel.split("/")
    if len(parts) != 2 or parts[0] != "output" or Path(rel).suffix.lower() != ".mp4":
        raise ValueError("正式源成片不是工程 output/ 下的独立 MP4")
    digest = storage.ident(record["sha256"], 64, "source SHA-256")
    plan = _approved_review(root, record["production_plan_id"])
    if plan.get("director_phase") != "video" or record.get("fps") != 24:
        raise ValueError("仅支持有正式导演审批证据的 24fps 成片")
    if type(record.get("frames")) is not int or not 1 <= record["frames"] <= 24 * MAX_SECONDS:
        raise ValueError("正式源成片时长超出 1 小时或帧数无效")
    selected = record.get("selection")
    if not isinstance(selected, list) or [x["shot_id"] for x in selected] != [s["shot_id"] for s in plan["shots"]]:
        raise ValueError("成片镜头选择与冻结导演计划不一致")
    cuts, cursor = [], 0
    for row, choice in zip(plan["shots"], selected):
        route = row["route"]
        timing = route["timing"]
        if (route.get("media_type") != "video" or timing["fps"] != 24
                or type(timing["end_frame"]) is not int or timing["start_frame"] != cursor
                or timing["end_frame"] <= cursor
                or choice["artifact"].get("kind") != "video"):
            raise ValueError("镜头证据非连续有效的视频帧窗")
        storage.ident(choice["attempt_id"], 32, "selected take")
        storage.ident(choice["artifact"]["sha256"], 64, "selected picture")
        cuts.append({"shot_id": row["shot_id"], "start_frame": cursor, "end_frame": timing["end_frame"]})
        cursor = timing["end_frame"]
    if cursor != record["frames"] or not cuts:
        raise ValueError("冻结镜头总帧数与正式成片收据不符")
    bound = record.get("soundtrack")
    if isinstance(bound, dict):
        from ai_studio.core.production import editorial_mix
        if bound.get("kind") == editorial_mix.KIND:
            editorial_mix.historical(root, plan, selected, record["visual_review_proofs"], bound, reserve=reserve)
            if editorial_context is not None:
                editorial_context["plan"] = plan
    # An approved historical master remains eligible after the user changes
    # the project. No newly chosen song or current unapproved clip is inferred.
    if fingerprint(root, rel) != digest:
        raise ValueError("正式源成片缺失或 SHA-256 改变；不能使用旧交付批准")
    verify_sidecars(root, export_id, record)
    return {"export_id": export_id, "relpath": rel, "sha256": digest,
            "production_plan_id": record["production_plan_id"], "frames": cursor,
            "fps": 24, "size": record["size"], "cuts": cuts,
            "sidecars": record.get("sidecars", {})}
