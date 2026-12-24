"""Asset attempts: one durable claim per render, immutable terminal receipts."""
from __future__ import annotations

from contextlib import contextmanager
import math
from pathlib import Path
import time
import uuid

from .storage import (checked, claim, directory, document, encoded, fail,
                      ident, image, publish, root_path, version)

COLLECTIONS = {"character":"characters", "wardrobe":"characters", "expression":"characters",
               "scene":"scenes", "prop":"props", "style":"styles"}
_SELECTORS = {"characters":{"view","outfit","expression","version"}, "scenes":{"view","version"},
              "props":{"state","view","version"}, "styles":{"version"}}
_PREFIX = "output/asset_tasks"


def task_record(task):
    fail(isinstance(task, dict), "asset task must be an object")
    tid = ident(task.get("task_id"), 64, "task_id")
    fp = ident(task.get("fingerprint"), 64, "asset task fingerprint")
    kind = task.get("kind")
    fail(isinstance(kind, str) and kind in COLLECTIONS, "invalid asset task kind")
    asset_id = task.get("asset_id")
    fail(isinstance(asset_id, str) and 0 < len(asset_id) <= 128
         and asset_id == asset_id.strip() and asset_id.isprintable()
         and not any(ch in asset_id for ch in ("\\", "/", ":")), "invalid asset_id")
    variant = task.get("variant")
    fail(isinstance(variant, dict) and not (set(variant) - _SELECTORS[COLLECTIONS[kind]])
         and all(isinstance(v, str) and v.strip() == v and 0 < len(v) <= 128
                 and v.isprintable() for v in variant.values()), "invalid asset task variant")
    deps = task.get("dependencies")
    fail(isinstance(deps, list) and len(deps) <= 128, "invalid asset task dependencies")
    deps = [ident(dep, 64, "dependency task_id") for dep in deps]
    fail(len(set(deps)) == len(deps) and tid not in deps, "invalid duplicate/self asset task dependency")
    return {"task_id":tid, "fingerprint":fp, "kind":kind, "asset_id":asset_id,
            "variant":dict(variant), "dependencies":sorted(deps)}


def base(task):
    return f"{_PREFIX}/{task['task_id']}/{task['fingerprint']}"


def checked_pins(root, task, pins, *, check=True):
    fail(isinstance(pins, dict) and set(pins) == set(task["dependencies"]),
         "asset dependency pins do not match declared dependencies")
    from .storage import relative

    out = {}
    for dep, pin in sorted(pins.items()):
        fail(isinstance(pin, dict), "invalid asset dependency pin")
        record = {"path":relative(pin.get("path")), "sha256":ident(pin.get("sha256"), 64, "dependency SHA-256")}
        if check:
            image(root, record, decode=False)
        out[dep] = record
    return out


def checkpoint(root, paths, validate_current):
    """Keep guards after payload validation and immediately before publication."""
    snapshot = {rel:version(root, rel) for rel in paths}
    def guard():
        if validate_current is not None:
            fail(validate_current() is not False, "asset approval/current task was revoked or changed")
        fail(all(version(root, rel) == old for rel, old in snapshot.items()),
             "asset input changed before immutable publication")
    return guard


def _attempt_root(task, aid):
    return base(task) + "/attempts/" + ident(aid, 32, "asset attempt_id")


def _attempts(root, task):
    folder = directory(root, base(task) + "/attempts")
    if not folder.exists():
        return []
    durable = []
    for entry in folder.iterdir():
        aid = ident(entry.name,32,"asset attempt_id")
        prefix = _attempt_root(task,aid)
        if checked(root,prefix+"/started.json").is_file():
            durable.append(aid)
        else:
            # A crash before atomic start publication can leave only a directory
            # and its temporary file; neither authorizes nor consumes a render.
            fail(all(p.name.startswith(".asset-") for p in directory(root,prefix).iterdir()),
                 "asset attempt has a result or candidate without a start receipt")
    return sorted(durable)


def _start(root, task, aid):
    prefix = _attempt_root(task, aid)
    try:
        receipt = document(root, prefix+"/started.json")
    except FileNotFoundError as exc:
        raise ValueError("asset attempt has no immutable start receipt") from exc
    fail(type(receipt.get("schema_version")) is int and receipt["schema_version"] == 1
         and receipt.get("status") == "pending"
         and receipt.get("task") == task and receipt.get("attempt_id") == aid,
         "asset start receipt does not match this task")
    ident(receipt.get("route_id"), 64, "asset route_id")
    fail(receipt.get("dependency_pins") == checked_pins(root, task, receipt.get("dependency_pins"), check=False),
         "invalid dependency pins in asset start receipt")
    fail(type(receipt.get("started_ns")) is int and receipt["started_ns"] > 0, "invalid asset start time")
    return prefix, receipt


def attempt(root, task, aid, *, verify_image=False):
    prefix, started = _start(root, task, aid)
    try:
        result = document(root, prefix + "/result.json")
    except FileNotFoundError:
        return started
    fail(all(result.get(k) == v for k,v in started.items() if k != "status")
         and result.get("status") in ("failed","candidate"),
         "asset result is not linked to its immutable start receipt")
    if result["status"] == "candidate":
        pin = result.get("candidate")
        fail(isinstance(pin, dict) and isinstance(pin.get("path"), str)
             and pin["path"].rsplit("/", 1)[0] == prefix
             and Path(pin["path"]).name == "candidate" + Path(pin["path"]).suffix,
             "asset candidate path does not belong to this attempt")
        ident(pin.get("sha256"), 64, "candidate SHA-256")
        if verify_image:
            measured, _, _ = image(root, pin)
            fail(measured == pin, "asset candidate metadata changed after render")
    return result


@contextmanager
def reserve_attempt(project_dir, task, *, route_id, dependency_pins, max_attempts=3,
                    validate_current=None):
    """Write a start receipt before dispatch; hold the lock while rendering."""
    root = root_path(project_dir)
    task = task_record(task)
    route_id = ident(route_id,64,"asset route_id")
    fail(type(max_attempts) is int and 1 <= max_attempts <= 32, "invalid asset attempt budget")
    with claim(root, base(task), create=True) as acquired:
        fail(acquired, "asset task is busy: another render owns this task fingerprint")
        fail(len(_attempts(root, task)) < max_attempts, "asset attempt budget exhausted")
        pins = checked_pins(root, task, dependency_pins, check=False)
        snapshot = checkpoint(root, [p["path"] for p in pins.values()], validate_current)
        checked_pins(root,task,pins)
        aid = uuid.uuid4().hex
        started = {"schema_version": 1, "status":"pending", "task":task, "attempt_id":aid,
                   "route_id":route_id, "dependency_pins":pins, "started_ns":time.time_ns()}
        publish(root, _attempt_root(task,aid)+"/started.json", encoded(started), guard=snapshot)
        yield started


def finish_attempt(project_dir, task, attempt_id, *, artifact=None, error=None, job_id=None,
                   wall_seconds=None, validate_current=None):
    root = root_path(project_dir)
    task = task_record(task)
    prefix, started = _start(root, task, attempt_id)
    fail((artifact is None) != (error is None), "complete an asset attempt with one candidate or one error")
    result = dict(started)
    if job_id is not None:
        fail(isinstance(job_id,str) and 0 < len(job_id) <= 128 and job_id.isprintable(), "invalid asset job_id")
        result["job_id"] = job_id
    if wall_seconds is not None:
        fail(type(wall_seconds) in (float,int) and math.isfinite(wall_seconds)
             and wall_seconds >= 0, "invalid wall_seconds")
        result["wall_seconds"] = wall_seconds
    inputs = [prefix+"/started.json"]
    if artifact is not None:
        fail(isinstance(artifact, dict), "asset pin must be an object")
        inputs.extend(p["path"] for p in started["dependency_pins"].values())
        inputs.append(artifact.get("path"))
    guard = checkpoint(root, inputs, validate_current)
    fail(_start(root,task,attempt_id)[1] == started, "asset start receipt changed")
    if error is not None:
        fail(isinstance(error,str) and 0 < len(error) <= 4096, "invalid asset error")
        result.update(status="failed",error=error)
    else:
        checked_pins(root, task, started["dependency_pins"])
        candidate, data, _ = image(root,artifact)
        candidate["path"] = prefix + "/candidate" + Path(candidate["path"]).suffix.lower()
        result.update(status="candidate", candidate=candidate)
    stored = attempt(root, task, attempt_id, verify_image=True)
    fail(stored["status"] == "pending" or stored == result, "asset attempt terminal receipt is immutable")
    if artifact is not None:
        publish(root, candidate["path"], data, guard=guard)
    publish(root,prefix+"/result.json",encoded(result),guard=guard)
    return result


def read_task(project_dir, task, *, dependency_pins=None):
    """Read status without creating any directories, locks, approvals, or candidates."""
    from .approval import inspect_decisions
    root = root_path(project_dir)
    task = task_record(task)
    pins = None if dependency_pins is None else checked_pins(root,task,dependency_pins)
    history = sorted((attempt(root,task,aid) for aid in _attempts(root,task)),
                     key=lambda row: (row["started_ns"],row["attempt_id"]))
    current = [row for row in history if pins is None or row["dependency_pins"] == pins]
    approvals = []
    rank = {"candidate":"needs_review", "failed":"failed", "pending":"interrupted"}
    status = "pending"
    scope = directory(root, f"{_PREFIX}/{task['task_id']}")
    if not current and scope.exists() and (history or any(p.name != task["fingerprint"] for p in scope.iterdir())):
        status = "stale"
    if current:
        latest = current[-1]
        status = rank[latest["status"]]
        if latest["status"] == "pending":
            with claim(root,base(task),create=False) as acquired:
                status = "interrupted" if acquired else "rendering"
        approvals = inspect_decisions(root,task,current)
        if any(row["promoted"] for row in approvals):
            status = "promoted"
        elif approvals:
            status = "approved"
    return {"task_id":task["task_id"],"fingerprint":task["fingerprint"],"status":status,
            "attempts":history,"approvals":approvals,"attempt_count":len(history)}
