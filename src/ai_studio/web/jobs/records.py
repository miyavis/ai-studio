"""Immutable workbench execution receipts (never a business/approval ledger)."""
from __future__ import annotations

from datetime import datetime, timezone
import os
import re

from ai_studio.core.asset_tasks.ledger import storage
from .boundaries import checked_file, read_bytes
from ai_studio.web.reads.paths import ReadBoundary

PROJECT_CLAIM = "output/workbench/jobs"
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_MAX_RECEIPTS = 8192
_UNAVAILABLE = {"status": "unavailable", "reason": "没有可验证的本任务节点或采样事件"}
_UNCERTAIN = {"code": "dispatch_uncertain", "message": "任务执行中断或回执缺失；请核对原任务账本和 ComfyUI 历史，不要重投。"}
TERMINAL = {"succeeded", "blocked", "failed", "needs_review", "submitted", "uncertain"}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def job_prefix(job_id):
    return f"{PROJECT_CLAIM}/{storage.ident(job_id, 32, 'job ID')}"


def project_bytes(root):
    return read_bytes(root, "project.json", 8 << 20)


def require_revision(root, action):
    if storage.sha(project_bytes(root)) != action["revision"]:
        from .actions import StaleJob
        raise StaleJob()


def write_start(root, job_id, action):
    start = {"job_id": job_id, "type": action["type"], "started_at": utc_now(), "action": action}
    storage.publish(root, job_prefix(job_id) + "/started.json", storage.encoded(start),
                    guard=lambda: require_revision(root, action))
    return start


def read_start(root, job_id):
    rel = job_prefix(job_id) + "/started.json"
    checked_file(root, rel)
    start = storage.document(root, rel)
    if start.get("job_id") != job_id or not isinstance(start.get("started_at"), str):
        raise ValueError("任务收据不完整，请检查工作台收据目录")
    from .actions import validate_action
    action = validate_action(start.get("action"))
    if start.get("type") != action["type"]:
        raise ValueError("任务收据类型不匹配")
    return start


def write_result(root, start, state, result=None, error=None):
    if state not in TERMINAL:
        raise ValueError("未知任务终态")
    receipt = {"start_sha256": storage.sha(storage.encoded(start)), "state": state, "finished_at": utc_now(),
               "result": result, "error": error}
    storage.publish(root, job_prefix(start["job_id"]) + "/result.json", storage.encoded(receipt))
    return receipt


def read_result(root, start):
    try:
        rel = job_prefix(start["job_id"]) + "/result.json"
        checked_file(root, rel)
        receipt = storage.document(root, rel)
    except FileNotFoundError:
        return None
    if (receipt.get("start_sha256") != storage.sha(storage.encoded(start))
            or not isinstance(receipt.get("state"), str) or receipt["state"] not in TERMINAL
            or not isinstance(receipt.get("finished_at"), str)):
        raise ValueError("任务收据与原请求不匹配")
    return receipt


def receipt_starts(root):
    directory = storage.directory(root, PROJECT_CLAIM)
    if not directory.is_dir():
        return []
    records = []
    with os.scandir(directory) as entries:
        for i, entry in enumerate(entries):
            if i >= _MAX_RECEIPTS:
                raise ValueError("工作台任务回执过多；停止登记新的任务")
            if not _HEX32.fullmatch(entry.name):
                continue
            try:
                row = read_start(root, entry.name)
            except FileNotFoundError:
                # Acquisition may make an empty directory before publication.
                continue
            except ReadBoundary:
                # Immutable publish has a brief link-to-temp interval. Do not
                # read a linked receipt. A live writer may finish publication;
                # a persistent alias is unsafe and the second read rejects it.
                with _job_claim(root, entry.name) as free:
                    if not free:
                        continue
                    row = read_start(root, entry.name)
            records.append(row)
    return sorted(records, key=lambda r: (r["started_at"], r["job_id"]), reverse=True)


def _public_result(value):
    # Receipts persist only the already-filtered ID/result fields; filter a
    # second time at the response boundary to fail closed on manual file edits.
    from .actions import public_result
    return public_result(value) if isinstance(value, dict) else None


def _job_claim(root, job_id):
    checked_file(root, job_prefix(job_id) + "/claim.lock", missing_ok=True)
    return storage.claim(root, job_prefix(job_id), create=False)


def view(root, start):
    try:
        receipt = read_result(root, start)
    except ReadBoundary:
        receipt = None
    if receipt is None:
        # A live request owns this OS lock throughout execution. A lock file on
        # disk alone does not establish liveness. Crash mode never resubmits.
        with _job_claim(root, start["job_id"]) as free:
            if free:
                try:
                    receipt = read_result(root, start)
                except ReadBoundary:
                    # A crash can leave a mechanically published but still
                    # linked result. Never read it or treat it as proof.
                    receipt = None
            if receipt is None:
                state = "uncertain" if free else "running"
                receipt = {"state": state, "finished_at": None, "result": None,
                           "error": dict(_UNCERTAIN) if free else None}
    from .actions import public_error
    action = start["action"]
    return {k: start[k] for k in ("job_id", "type", "started_at")} | {
        **{k: receipt[k] for k in ("state", "finished_at")},
        "result": _public_result(receipt.get("result")),
        "error": public_error(receipt.get("error")),
        "progress": dict(_UNAVAILABLE),
        "target": {k: action[k] for k in ("shot_id", "plan_id", "task_id", "render_plan_id", "attempt_id", "mode", "candidate_id", "route_id")
                   if k in action},
    }
