"""Deterministic, read-only DAG of authored asset needs, not an approval ledger."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import heapq
import json
import re

from ai_studio.core.director.continuity import resolve_continuity
from ai_studio.core.production.qwen_visual import ordered_requests

_MAX_SHOTS = 2048
_MAX_TASKS = 512
_MAX_EDGES = 8192
_CHAR = frozenset(("view", "outfit", "expression", "version"))
_VARIANTS = {
    "character": _CHAR, "wardrobe": _CHAR, "expression": _CHAR,
    "scene": {"view", "version"}, "prop": {"state", "view", "version"},
    "style": {"version"},
}
_KEY = {"kind", "asset_id", "variant"}


def _digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _object(value, label, allowed=None):
    if not isinstance(value, dict) or (allowed is not None and set(value) - allowed):
        raise ValueError(f"invalid asset task {label}")
    return value


def _label(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 256 or not value.isprintable():
        raise ValueError(f"asset task {label} requires bounded, printable text")
    return value.strip()


def _identity(value):
    kind = _label(value.get("kind"), "kind")
    if kind not in _VARIANTS:
        raise ValueError(f"unknown asset task kind: {kind}")
    asset_id = _label(value.get("asset_id"), "asset_id")
    if (asset_id != value["asset_id"] or len(asset_id) > 128
            or any(ord(ch) in (47, 58, 92) for ch in asset_id)):
        raise ValueError("asset task asset_id must match the registry key exactly, max 128 characters, no colon or path separators")
    raw = _object(value.get("variant", {}), "variant", _VARIANTS[kind])
    variant = {k: _label(raw[k], f"variant.{k}").casefold() for k in sorted(raw)}
    if any(not 0 < len(v) <= 128 or not v.isprintable() for v in variant.values()):
        raise ValueError("asset task normalized variant values require 1-128 printable characters")
    need = {"wardrobe": "outfit", "expression": "expression"}.get(kind)
    if need and need not in variant:
        raise ValueError(f"asset task kind {kind} requires variant.{need}")
    return {"kind": kind, "asset_id": asset_id, "variant": variant}


def _rows(value, label, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"asset task {label} must be a list with at most {limit} entries")
    return value


def _authored(project, entry, shot_ids):
    entry = _object(entry, "requirement", _KEY | {"required_by", "prompt", "workflow", "depends_on"})
    identity = _identity(entry)
    usage = _rows(entry.get("required_by", []), "required_by", _MAX_SHOTS)
    if not all(type(sid) is int and sid in shot_ids for sid in usage) or len(set(usage)) != len(usage):
        raise ValueError("asset task required_by needs unique existing shot IDs")
    fields = {}
    if "prompt" in entry:
        prompt = entry["prompt"]
        if (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8192
                or any(not ch.isprintable() and ord(ch) not in (9, 10, 13) for ch in prompt)):
            raise ValueError("asset task prompt must be nonempty, bounded author text")
        fields["prompt"] = prompt.strip()
    if "workflow" in entry:
        workflow = _label(entry["workflow"], "workflow")
        workflows = _object(project["production"].get("workflows", {}), "workflow registry")
        recipe = _object(workflows.get(workflow), f"registered workflow {workflow}")
        output = _object(recipe.get("output"), f"workflow {workflow} output")
        pin = _label(recipe.get("sha256"), f"workflow {workflow} sha256").lower()
        if output.get("media_type") != "image" or not re.fullmatch(r"[a-f0-9]{64}", pin):
            raise ValueError(f"asset task workflow {workflow} must be a pinned still image workflow")
        _label(recipe.get("path"), f"workflow {workflow} path")
        _label(recipe.get("version"), f"workflow {workflow} version")
        fields.update(workflow=workflow, workflow_sha256=pin, _workflow_fingerprint=_digest(recipe))
    if "depends_on" in entry:
        dependencies = [_digest(_identity(_object(key, "dependency selector", _KEY)))
                        for key in _rows(entry["depends_on"], "depends_on", 64)]
        if len(set(dependencies)) != len(dependencies):
            raise ValueError("asset task dependency selectors must be unique")
        fields["dependencies"] = sorted(dependencies)
    return identity, usage, fields


def _shot_requests(project, shot):
    """Infer only existing reference requests and explicit props/style authoring."""
    cast = _rows(shot.get("cast", []), "shot.cast", 64)
    if any(_label(name, "cast ID") != name for name in cast) or len(set(cast)) != len(cast):
        raise ValueError("asset task shot.cast needs unique exact asset IDs")
    scene = shot.get("scene_id")
    if scene is not None and _label(scene, "scene_id") != scene:
        raise ValueError("asset task scene_id must match the registry key exactly")
    opts = _object(shot.get("production", {}), "shot.production")
    assets = _object(opts.get("assets", {}), "shot.production.assets")
    continuity, references = resolve_continuity(project, shot)
    if continuity is None:
        if "reference_slots" in assets:
            references = ordered_requests(assets, cast, scene)
        else:
            characters = _object(assets.get("characters", {}), "shot asset character selectors", set(cast))
            variant = _object(assets.get("scene", {}), "shot scene selectors", _VARIANTS["scene"])
            if variant and scene is None:
                raise ValueError("asset task scene selectors require a shot.scene_id")
            references = [("character", name, characters.get(name, {}), None) for name in cast]
            if scene is not None:
                references.append(("scene", scene, variant, None))
    for kind, asset_id, variant, role in references:
        variant = _object(variant, "shot reference selectors", _VARIANTS[kind])
        if role is None and "camera_angle" in assets and "view" not in variant:
            variant = {**variant, "view": _label(assets["camera_angle"], "camera_angle")}
        if kind == "character":
            if role == "wardrobe" or role is None and "outfit" in variant:
                kind = "wardrobe"
            elif "expression" in variant:
                kind = "expression"
        yield _identity({"kind": kind, "asset_id": asset_id, "variant": variant}), True

    if continuity is not None:
        for asset_id, state in continuity["props"].items():
            yield _identity({"kind": "prop", "asset_id": asset_id, "variant": {"state": state}}), False
    authored = _object(opts.get("asset_tasks", {}), "shot.production.asset_tasks", {"props", "styles"})
    for field, kind in (("props", "prop"), ("styles", "style")):
        for entry in _rows(authored.get(field, []), field, 32):
            entry = _object(entry, f"shot {kind}", {"asset_id", "variant"})
            yield _identity({**entry, "kind": kind}), False


def _topology(tasks, followers, priority):
    degree = {tid: len(task.get("dependencies", [])) for tid, task in tasks.items()}
    ready = [(priority[t], t) for t, count in degree.items() if not count]
    heapq.heapify(ready)
    order = []
    while ready:
        _, tid = heapq.heappop(ready)
        order.append(tid)
        for successor in followers[tid]:
            degree[successor] -= 1
            if degree[successor] == 0:
                heapq.heappush(ready, (priority[successor], successor))
    if len(order) != len(tasks):
        names = ", ".join(sorted({tasks[tid]["asset_id"] for tid, count in degree.items() if count})[:8])
        raise ValueError(f"asset task dependency cycle: {names}")
    return order


def _build(project, config):
    _object(config, "production.asset_tasks", {"enabled", "requirements", "max_attempts"})
    max_attempts = config.get("max_attempts", 3)
    if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
        raise ValueError("asset task max_attempts must be an integer from 1 to 5")
    if config.get("enabled") is not True or project["production"].get("enabled") is not True:
        raise ValueError("asset tasks require explicit production.enabled and production.asset_tasks.enabled")
    shots = _rows(project.get("shots", []), "project.shots", _MAX_SHOTS)
    ids = [s.get("shot_id") if isinstance(s, dict) else None for s in shots]
    if not all(type(sid) is int and 0 < sid < 2**63 for sid in ids) or len(set(ids)) != len(ids):
        raise ValueError("asset task project.shots require unique positive shot IDs")
    task_ids_by_shot = {sid: set() for sid in sorted(ids)}
    reference_ids_by_shot = {sid: set() for sid in sorted(ids)}
    tasks = {}

    def register(identity, usages, fields):
        tid = _digest(identity)
        if tid not in tasks:
            if len(tasks) >= _MAX_TASKS:
                raise ValueError(f"asset tasks are limited to {_MAX_TASKS} unique requirements")
            tasks[tid] = {**identity, "task_id": tid, "_usage": set()}
        task = tasks[tid]
        for key, value in fields.items():
            if key in task and task[key] != value:
                raise ValueError(f"conflicting asset task {key} for {identity['kind']} {identity['asset_id']}")
            task[key] = value
        task["_usage"].update(usages)
        for sid in usages:
            task_ids_by_shot[sid].add(tid)
        return tid

    shot_ids = set(ids)
    for entry in _rows(config.get("requirements", []), "requirements", _MAX_TASKS):
        register(*_authored(project, entry, shot_ids))
    for shot in sorted(shots, key=lambda item: item["shot_id"]):
        sid = shot["shot_id"]
        for identity, reference in _shot_requests(project, shot):
            tid = register(identity, [sid], {})
            if reference:
                reference_ids_by_shot[sid].add(tid)

    followers = defaultdict(list)
    edges = 0
    for tid, task in tasks.items():
        for dep in task.setdefault("dependencies", []):
            if dep not in tasks:
                raise ValueError(f"unknown asset task dependency for {task['asset_id']}: {dep}")
            followers[dep].append(tid)
            edges += 1
            if edges > _MAX_EDGES:
                raise ValueError(f"asset task graph is limited to {_MAX_EDGES} dependency edges")
    order = _topology(tasks, followers, dict.fromkeys(tasks, 0))
    affected = {tid: task["_usage"].copy() for tid, task in tasks.items()}
    for tid in reversed(order):
        for dep in tasks[tid]["dependencies"]:
            affected[dep].update(affected[tid])
    for tid in order:
        task = tasks[tid]
        task["fingerprint"] = _digest({
            "schema_version": 1, "task_id": tid, "prompt": task.get("prompt"),
            "workflow": task.get("workflow"), "workflow_fingerprint": task.pop("_workflow_fingerprint", None),
            "dependencies": [[dep, tasks[dep]["fingerprint"]] for dep in task["dependencies"]],
        })
        task.update(required_by=sorted(task.pop("_usage")), affected_shots=sorted(affected[tid]))
    prioritized = _topology(tasks, followers, {tid: -len(affected[tid]) for tid in tasks})
    return [tasks[tid] for tid in prioritized], [
        {"shot_id": sid, "task_ids": sorted(task_ids_by_shot[sid]),
         "reference_task_ids": sorted(reference_ids_by_shot[sid])}
        for sid in task_ids_by_shot
    ], max_attempts


def plan_asset_dag(project):
    """Build the authored dependency graph without reading or modifying assets."""
    result = {"schema_version": 1, "status": "disabled", "enabled": False,
              "tasks": [], "shot_requirements": [], "blocked_reasons": []}
    production = project.get("production") if isinstance(project, dict) else None
    if not isinstance(production, dict) or "asset_tasks" not in production:
        return result
    config = production["asset_tasks"]
    if isinstance(config, dict) and config.get("enabled") is False:
        return result
    result["enabled"] = True
    try:
        tasks, requirements, max_attempts = _build(project, config)
    except (ValueError, TypeError, RecursionError) as exc:
        return {**result, "status": "blocked", "blocked_reasons": [str(exc)]}
    return {**result, "status": "ready", "tasks": tasks, "shot_requirements": requirements,
            "max_attempts": max_attempts}
