"""Explicit original-job recovery for the formal per-shot production CLI."""
from __future__ import annotations

import io
import tempfile
from pathlib import Path
from ai_studio.core.asset_tasks.ledger import storage
from . import pipeline as p, durable, routing, qwen_visual
from .image_contract import require_canvas


def approved_context(project_dir, sid, pid, contracts=None):
    # Fresh full plan with asset evidence rechecked at the end of this read;
    # never retain the snapshot across a dispatch/recovery guard.
    root, project, plan = p._context(project_dir, _image_contracts=contracts, _reuse_asset_snapshot=True)
    row = p._select(plan, sid)
    p._match(plan, pid)
    p._review(root, plan, 'check')
    if row['route']['media_type'] == 'video' and not row['route'].get('director_source'):
        from ai_studio.core.review.quality import ensure_storyboard_review
        ensure_storyboard_review(project, root)
    return root, project, plan, row


def lock_dir(sid):
    return f"output/production/shot_claims/{p._shot_id(sid)}"


def recover_shot(project_dir, sid, aid, pid, *, client=None):
    p._id(aid, 32, "attempt_id")
    contracts = {}
    root, project, plan, row = approved_context(project_dir, sid, pid, contracts)
    if str(sid) in plan.get("video_carry_forward", {}):
        raise p.Blocked("carried video requires its original adoption, not current-plan recovery")
    def current():
        approved_context(root, sid, pid)
    with storage.claim(root, lock_dir(sid), create=True) as acquired:
        if not acquired:
            raise p.Blocked("镜头正在渲染或恢复")
        current()
        directory = p._attempt_dir(root, pid, sid) / aid
        prefix = directory.relative_to(root).as_posix()
        receipts = p._receipts(root, pid, sid)
        record = next((r for r in receipts if r["attempt_id"] == aid), None)
        if record is None or record["route_id"] != row["route"]["route_id"]:
            raise p.Blocked("尝试不存在或不属于当前批准的计划")
        if record["status"] in ("rendered", "failed"):
            if record["status"] == "rendered":
                p._artifact(root, record["artifact"])
            return record
        start = storage.document(root, prefix + "/started.json")
        _, submitted = durable.read_dispatch(root, prefix, start)
        if submitted is None:
            raise p.Blocked("无已确认的 job ID；请人工检查本机任务，不要重新发单")
        audio_guided = row["route"].get("render_mode") == "pika-dialogue-take"
        if audio_guided:
            from . import director_take
            output = director_take.OUTPUT
        else:
            output = project["production"]["workflows"][row["route"]["workflow_id"]]["output"]
        if (submitted["output_node"], submitted["media_type"], submitted["output_key"]) != (
                output["node"], output["media_type"], output["key"]):
            raise p.Blocked("提交记录与当前审定图不符")
        api = durable.HistoryClient() if client is None else client
        history = api.lookup(submitted["job_id"])
        current()
        if history is None:
            return record | {"note": "任务尚未出现在历史；没有提交新任务"}
        state = durable.history_state(history, submitted)
        result = start | {"job_id": submitted["job_id"], "prompt_id": submitted["job_id"]}
        if state.get("status_str") == "error":
            result.update(status="failed", error="ComfyUI confirmed terminal execution error")
        else:
            if state.get("status_str") != "success" or state.get("completed") is not True:
                return record | {"note": "后端尚未确认完成；没有再次提交"}
            data, suffix = durable.history_output(api, history, submitted)
            kind = submitted["media_type"]
            if kind == "image":
                contract = contracts[sid]
                require_canvas(routing._check_image(data, suffix), contract["canvas"])
                if "repair" in contract:
                    source, mask = contract["repair"]
                    source_bytes=routing._asset_bytes(root,source)
                    mask_bytes=routing._asset_bytes(root,mask)
                    qwen_visual.verify_repair_pixels(data,io.BytesIO(source_bytes),io.BytesIO(mask_bytes))
            else:
                with tempfile.TemporaryDirectory(prefix="recovered-visual-") as tmp:
                    video = Path(tmp) / ("candidate" + suffix)
                    video.write_bytes(data)
                    if audio_guided:
                        if suffix != ".mp4":
                            raise p.Blocked("严格口型路线必须恢复原 MP4")
                        director_take.verify_picture(video, row)
                    else:
                        routing._silent_video(video, suffix)
            current()
            # Recovery never overwrites a possibly partial original candidate.
            rid = storage.sha(storage.encoded({"recover": aid, "prefix": submitted["output_prefix"]}))[:32]
            path = f"output/production/candidates/{sid}/{rid}/candidate{suffix}"
            storage.publish(root, path, data, guard=current)
            result.update(status="rendered", render_id=rid, workflow_id=row["route"]["workflow_id"],
                          artifact={"path":path, "sha256":storage.sha(data), "kind":kind})
        durable.save_result(root, prefix, result, guard=current)
        return result


def same_effect_pending(root,sid,pid,route_id,attempts):
    """Immutable effect index: scan matching route IDs across prior plan directories.

    Render calls this under the per-shot OS lock; status reports can read it
    without writing. Unrelated newly approved effects do not reuse old output.
    """
    rows=[r for r in attempts if r["status"] in ("submitted","unconfirmed")]
    folder=p._path(root,"output/production/attempts")
    if folder.is_dir() and route_id:
        for entry in folder.iterdir():
            previous=p._id(entry.name,64,"historical plan_id")
            if previous==pid:continue
            for r in p._receipts(root,previous,sid):
                if r["route_id"]==route_id and r["status"] in ("submitted","unconfirmed"):
                    rows.append(r|{"next_step":("old approval is stale; inspect-job using ORIGINAL plan/attempt "
                                    "then explicit new-take --acknowledge-prior-job after verified terminal state"
                                    if r["status"]=="submitted" else
                                    "old ambiguous job: manual queue/history check; explicit new-take --acknowledge-unconfirmed")})
    return sorted(rows,key=lambda r:(r["started_ns"],r["attempt_id"]))


def inspect_job(project_dir,sid,aid,pid,*,client=None):
    """Read-only proof of an already-submitted job, even if its approval expired.

    No output bytes are read, no candidate is published, and no POST is sent.
    """
    root=Path(project_dir).resolve(strict=True)
    p._id(aid,32,"attempt_id")
    prefix=(p._attempt_dir(root,pid,sid)/aid).relative_to(root).as_posix()
    start=storage.document(root,prefix+"/started.json")
    if (start.get("attempt_id"),start.get("shot_id"),start.get("plan_id"))!=(aid,sid,pid):
        raise p.Blocked("原尝试标识不匹配")
    _,submitted=durable.read_dispatch(root,prefix,start)
    if submitted is None:raise p.Blocked("没有已确认 ID，请人工查看队列或历史；不重投")
    api=durable.HistoryClient() if client is None else client
    history=api.lookup(submitted["job_id"])
    response={"status":"observed","shot_id":sid,"plan_id":pid,"attempt_id":aid,
              "job_id":submitted["job_id"],"remote_state":"not_found","publication":False}
    if history is None:return response
    state=durable.history_state(history,submitted)
    if state.get("status_str")=="error":
        response["remote_state"]="error"
    elif state.get("status_str")=="success" and state.get("completed") is True:
        durable.history_entry(history,submitted)
        response["remote_state"]="success"
    else:response["remote_state"]="not_completed"
    return response
