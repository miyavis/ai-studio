"""Import only an exact, explicitly verified Pika take into the same plan ledger."""
from __future__ import annotations

from pathlib import Path
import json
import tempfile
import time
import uuid

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.comfy.runner import video_dialogue as packet, video_dialogue_finish as take
from . import durable, pipeline as p, routing
from .shot_recovery import approved_context, lock_dir

OUTPUT = {"node": "7", "key": "images", "media_type": "video"}


def _publish_picture(root, row, render_id, data, guard):
    sid = row["shot_id"]
    path = f"output/production/candidates/{sid}/{render_id}/candidate.mp4"
    storage.publish(root, path, data, guard=guard)
    return {"path": path, "sha256": p._sha(data), "kind": "video"}


def verify_picture(path, row):
    route = row["route"]
    src = route.get("pika_opening_resize") or route["director_source"]
    take._video(path, route["render_frames"], {"width": src["width"], "height": src["height"]})


def render_take(root, row, plan_id, client, guard):
    """Submit an explicitly approved strict Pika graph through the durable client."""
    sid = row["shot_id"]
    root,take_plan,take_files = packet._build(root,sid)
    if (take_plan.get("director", {}).get("production_plan_id") != plan_id
            or take_plan["director"].get("route_id") != row["route"]["route_id"]):
        raise p.Blocked("严格音轨包不属于当前已批准计划")
    ident = take_plan["plan_id"]
    packet._prepare_packet(*packet._packet_from_build(root,take_plan,take_files,ident))
    # In Web jobs this is also the selected previous-attempt guard under the
    # native per-shot lock; do not bypass that client's scoped transport.
    capabilities = client.capabilities()
    staged = packet.stage_take(root, sid, ident, capabilities=capabilities, _capture_identity=True)
    execution_path = Path(staged["graph"]).relative_to(root).as_posix()
    raw = storage.bounded(root, execution_path, 2 << 20)
    if p._sha(raw) != staged["graph_sha256"]:
        raise p.Blocked("本机预检后的执行图摘要发生变化")
    graph = json.loads(raw)
    render_id = uuid.uuid4().hex
    graph[OUTPUT["node"]]["inputs"]["filename_prefix"] = "production_" + render_id
    # Attach a fresh exact proof of the same graph and staged inputs right
    # before the single durable POST. A concurrent process cannot substitute
    # an unreviewed packet, local backend or replaced opening/audio guide.
    guard()
    still_staged = packet._verify_staged_take(root, sid, ident, staged, capabilities=capabilities)
    if staged != still_staged or storage.bounded(root, execution_path, 2 << 20) != raw:
        raise p.Blocked("本机口型输入或执行图已变化")
    job = client.submit(graph)
    history = client.wait(job)
    state = history.get("status") or {}
    if state.get("status_str") != "success" or state.get("completed") is not True:
        raise p.Blocked("口型作业未报告明确成功；禁止重发未确认任务")
    entries = history.get("outputs", {}).get(OUTPUT["node"], {}).get(OUTPUT["key"])
    if not isinstance(entries, list) or len(entries) != 1 or routing._output_entry(entries[0], "video") != ".mp4":
        raise p.Blocked("严格口型路线必须输出唯一 MP4 视频")
    data = client.read_output(entries[0])
    if not isinstance(data, bytes) or not 0 < len(data) <= 256 << 20:
        raise p.Blocked("无效的口型候选媒体大小")
    with tempfile.TemporaryDirectory(prefix="director-pika-verify-") as folder:
        source = Path(folder) / "video.mp4"
        source.write_bytes(data)
        verify_picture(source, row)
    artifact = _publish_picture(root, row, render_id, data, guard)
    return {"status": "rendered", "render_id": render_id, "workflow_id": "pika-dialogue-take",
            "route_id": row["route"]["route_id"], "media_type": "video", "job_id": job, "prompt_id": job,
            "path": artifact["path"], "sha256": artifact["sha256"]}


def import_take(project_dir, shot_id, plan_id, take_plan_id, prompt_id, video_sha256):
    """Verify the pre-staged local graph/history and import silent picture only."""
    root, _, _, row = approved_context(project_dir, shot_id, plan_id)
    if row["route"].get("render_mode") != "pika-dialogue-take":
        raise p.Blocked("本镜不是导演批准的严格口型路线")
    pin = {"take_plan_id": p._id(take_plan_id, 64, "take_plan_id"),
           "source_job_id": prompt_id, "source_video_sha256": p._id(video_sha256, 64, "video_sha256")}
    route_id = row["route"]["route_id"]
    identity = {"plan_id": plan_id, "shot_id": shot_id, "route_id": route_id, "take": pin}
    aid = p._sha(p._bytes(identity))[:32]

    def guard():
        _, _, _, current = approved_context(root, shot_id, plan_id)
        if current["route"]["route_id"] != route_id:
            raise p.Blocked("音轨、导演首帧或镜头计划在导入期间变化")

    with storage.claim(root, lock_dir(shot_id), create=True) as acquired:
        if not acquired:
            raise p.Blocked("本镜已有进行中的操作")
        _, _, pack, _, endpoint, source = take._scope(root, shot_id, take_plan_id, prompt_id, video_sha256)
        proof = pack.get("director") or {}
        if proof.get("production_plan_id") != plan_id or proof.get("route_id") != route_id:
            raise p.Blocked("原作业并非为当前正式导演计划准备")
        attempts = p._receipts(root, plan_id, shot_id)
        existing = next((r for r in attempts if r["attempt_id"] == aid), None)
        if existing and existing["status"] == "rendered":
            p._artifact(root, existing["artifact"])
            guard()
            return existing

        # Decode/probe only a private immutable copy of the previously
        # reviewed silent video. Do not copy any model-generated soundtrack.
        with tempfile.TemporaryDirectory(prefix="director-take-import-") as name:
            work = Path(name)
            original = work / "original.mp4"
            with original.open("xb") as dest:
                take._content(source, video_sha256, dest)
            verify_picture(original, row)
            data = take._read(original, 256 << 20)
            *_, current_endpoint, current_source = take._scope(root, shot_id, take_plan_id, prompt_id, video_sha256)
            if endpoint != current_endpoint or source != current_source:
                raise p.Blocked("导入期间本机实例或原作业已变化")
            take._content(current_source, video_sha256)
            guard()

        prefix = (p._attempt_dir(root, plan_id, shot_id) / aid).relative_to(root).as_posix()
        start_file = prefix + "/started.json"
        start = {"schema_version": 1, "plan_id": plan_id, "shot_id": shot_id, "route_id": route_id,
                 "attempt_id": aid, "started_ns": time.time_ns(), "status": "pending", "submission_protocol": 2,
                 "take_import": pin}
        if existing is None:
            storage.publish(root, start_file, p._bytes(start), guard=guard)
        else:
            saved = storage.document(root, start_file)
            if saved != start | {"started_ns": saved.get("started_ns")}:
                raise p.Blocked("旧的中断导入记录不符")
            start = saved
        artifact = _publish_picture(root, row, aid, data, guard)
        result = start | {"status": "rendered", "render_id": aid, "workflow_id": "pika-dialogue-take",
                          "artifact": artifact, "provenance": "EXACT_LOCAL_HISTORY_AND_APPROVED_INPUTS",
                          "mouth_accuracy_verified": False}
        durable.save_result(root, prefix, result, guard=guard)
        return result
