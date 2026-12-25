"""Authenticate local job-to-prompt bindings from native immutable receipts."""
from __future__ import annotations

from datetime import datetime, timezone
from itertools import islice

from ai_studio.core.asset_tasks.ledger import storage
from .monitor import verified_queue_progress

_ERRS = (OSError, ValueError, KeyError, TypeError, RuntimeError, OverflowError)
_MAX_NATIVE_ATTEMPTS = 256
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _original_attempt(view, start):
    old = (view.get("result") or {}).get("attempt_id")
    return old or (start["action"].get("attempt_id") if start["type"].endswith("_recover") else None)


def _start_ns(start):
    dt = datetime.fromisoformat(start["started_at"]) - _EPOCH
    return ((dt.days * 86400 + dt.seconds) * 1_000_000 + dt.microseconds) * 1000


def _known(root, prefix, native, view, start, reader):
    since = _start_ns(start)
    expected = _original_attempt(view, start)
    if expected and native["attempt_id"] != expected:
        return None
    if not expected and native["started_ns"] < since:
        return None
    result = storage.checked(root, prefix + "/result.json")
    if result.exists():
        return None  # completed originals do not display old queue occupancy
    intent, accepted = reader(root, prefix, native)
    return (native, accepted) if intent is not None else None


def _production(root, view, start):
    from ai_studio.core.production import durable
    action = start["action"]
    result = view.get("result") or {}
    pid, sid = result.get("plan_id", action["plan_id"]), action["shot_id"]
    base = f"output/production/attempts/{pid}/{sid}"
    exact = _original_attempt(view, start)
    if exact:
        attempts = [exact]
    else:
        directory = storage.directory(root, base)
        if not directory.is_dir():
            return None
        attempts = [entry.name for entry in islice(directory.iterdir(), _MAX_NATIVE_ATTEMPTS + 1)]
    if len(attempts) > _MAX_NATIVE_ATTEMPTS:
        return None
    found = []
    for aid in attempts:
        prefix = base + "/" + storage.ident(aid, 32, "attempt ID")
        try:
            native = storage.document(root, prefix + "/started.json")
            if (native.get("shot_id"), native.get("plan_id"), native.get("attempt_id")) != (sid, pid, aid):
                return None
            accepted = _known(root, prefix, native, view, start, durable.read_dispatch)
            if accepted:
                found.append(accepted)
        except FileNotFoundError:
            continue
    return found[0] if len(found) == 1 else None


def _asset(root, view, start):
    from ai_studio.core.asset_tasks.dag import plan_asset_dag
    from ai_studio.core.asset_tasks.gate import load_project
    from ai_studio.core.asset_tasks.ledger import lifecycle, submission
    action = start["action"]
    _, project, _ = load_project(root)
    task = next((t for t in plan_asset_dag(project).get("tasks", []) if t["task_id"] == action["task_id"]), None)
    if task is None:
        return None
    task = lifecycle.task_record(task)
    exact = _original_attempt(view, start)
    if exact:
        attempts = [exact]
    else:
        directory = storage.directory(root, lifecycle.base(task) + "/attempts")
        if not directory.is_dir():
            return None
        attempts = [entry.name for entry in islice(directory.iterdir(), _MAX_NATIVE_ATTEMPTS + 1)]
    if len(attempts) > _MAX_NATIVE_ATTEMPTS:
        return None
    found = []
    for aid in attempts:
        try:
            prefix, native = lifecycle._start(root, task, aid)
            if native.get("render_plan_id") != action["render_plan_id"]:
                continue
            accepted = _known(root, prefix, native, view, start, submission.read)
            if accepted:
                found.append(accepted)
        except FileNotFoundError:
            continue
    return found[0] if len(found) == 1 else None


def dispatch_after_error(root, start):
    """If native dispatch evidence exists, never convert a post-POST error into a clean block."""
    kind = start["type"]
    try:
        if kind in {"music_render", "music_recover"}:
            from .music import accepted
            binding = accepted(root, start)
            return {**binding, "status": "submitted"} if binding else {"status": "uncertain"}
        if kind in {"production_render", "production_new_take"}:
            result = _production(root, {}, start)
        elif kind == "asset_render":
            result = _asset(root, {}, start)
        else:
            return None
    except _ERRS:
        return {"status": "uncertain"}
    if result is None:
        return None
    native, accepted = result
    status = {"status": "unconfirmed", "attempt_id": native["attempt_id"]}
    if accepted is not None:
        status.update(status="submitted", job_id=accepted["job_id"])
    return status | {key: native[key] for key in ("plan_id", "shot_id", "render_plan_id") if key in native}


def add_queue_progress(root, starts, views):
    bindings = {}
    inspected = 0
    for view, start in zip(views, starts):
        if len(bindings) >= 4 or inspected >= 8:
            break
        if view["state"] not in {"running", "submitted", "uncertain"}:
            continue
        kind = view["type"]
        inspected += 1
        try:
            if kind in {"music_render", "music_recover"}:
                from .music import accepted
                binding = accepted(root, start)
                if binding is not None:
                    bindings[view["job_id"]] = binding
                continue
            if kind.startswith("production_"):
                receipt = _production(root, view, start)
            elif kind in {"asset_render", "asset_recover"}:
                receipt = _asset(root, view, start)
            else:
                continue
            if receipt is not None and receipt[1] is not None:
                bindings[view["job_id"]] = receipt[1]
        except _ERRS:
            # A changing/incomplete receipt does not count as an observation.
            continue
    observations = verified_queue_progress(bindings)
    for view in views:
        if view["job_id"] in observations:
            view["progress"] = observations[view["job_id"]]
