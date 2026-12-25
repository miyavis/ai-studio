"""Music workbench receipts bind a native accepted task, never a guessed queue entry."""
from __future__ import annotations

import re

from ai_studio.core.asset_tasks.ledger import storage

from . import records
from .boundaries import checked_file

_ROUTE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
_PROMPT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
MUSIC_JOBS = {"music_preflight", "music_render", "music_recover"}


def validate(action):
    from ai_studio.web.actions.music import MODES, _text_enum
    if action["type"] == "music_recover":
        storage.ident(action["candidate_id"], 32, "candidate ID")
        return
    route = action["route_id"]
    if not isinstance(route, str) or not _ROUTE.fullmatch(route):
        raise ValueError("需要受支持的音乐模型 ID")
    _text_enum(action["mode"], MODES, "不支持的音频用途")
    seed = action["seed"]
    if seed is not None and (type(seed) is not int or not 0 <= seed <= (1 << 53) - 1):
        raise ValueError("seed 必须是浏览器安全范围内的非负整数")
    if action["type"] == "music_render":
        if action["confirm_original"] is not True or action["accept_license"] is not True:
            raise ValueError("生成前必须确认原创用途并核对该模型许可")


def _binding_path(start):
    return records.job_prefix(start["job_id"]) + "/music-dispatch.json"


def _bound(receipt):
    if not isinstance(receipt, dict) or receipt.get("state") != "submitted":
        raise ValueError("音乐提交未确认")
    candidate = storage.ident(receipt.get("candidate_id"), 32, "candidate ID")
    digest = storage.ident(receipt.get("graph_sha256"), 64, "music graph SHA-256")
    prompt = receipt.get("prompt_id", receipt.get("job_id"))
    if not isinstance(prompt, str) or not _PROMPT.fullmatch(prompt):
        raise ValueError("音乐回执的作业 ID 无效")
    return {"state": "submitted", "candidate_id": candidate, "job_id": prompt, "graph_sha256": digest}


def remember(root, start, receipt):
    payload = {"start_sha256": storage.sha(storage.encoded(start)), "accepted": _bound(receipt)}
    rel = _binding_path(start)
    checked_file(root, rel, missing_ok=True)
    storage.publish(root, rel, storage.encoded(payload))


def accepted(root, start):
    if start["type"] not in {"music_render", "music_recover"}:
        return None
    rel = _binding_path(start)
    if checked_file(root, rel, missing_ok=True) is None:
        return None
    payload = storage.document(root, rel)
    if payload.get("start_sha256") != storage.sha(storage.encoded(start)):
        return None
    return _bound(payload.get("accepted"))


def execute(root, start):
    from ai_studio.core import music
    from .actions import _verify_boundary

    action = start["action"]
    kind = action["type"]

    def guard():
        _verify_boundary(root, action)

    guard()
    if kind == "music_preflight":
        from ai_studio.web.reads.model import _scrub
        try:
            result = music.preflight(root, action["route_id"], mode=action["mode"], seed=action["seed"])
        except music.MusicError as exc:
            return {"status": "blocked", "route_id": action["route_id"],
                    "preflight_reason": _scrub(str(exc)[:350], root)}
    elif kind == "music_render":
        result = music.render(root, action["route_id"], mode=action["mode"], seed=action["seed"],
                              confirm_original=True, accept_license=True, guard=guard,
                              on_submit=lambda receipt: remember(root, start, receipt))
    elif kind == "music_recover":
        existing = next((row for row in music.status(root)["candidates"]
                         if row.get("candidate_id") == action["candidate_id"]), None)
        if existing is None or existing.get("state") not in {"submitted", "unconfirmed"}:
            raise ValueError("当前候选没有可复核的已提交回执；不要重投")
        if existing["state"] == "submitted":
            remember(root, start, existing)
        result = music.recover(root, action["candidate_id"], guard=guard)
    else:
        raise ValueError("不支持的音乐任务")
    if not isinstance(result, dict):
        return result
    if kind == "music_preflight":
        return {"status": "ready", **result, "route_id": action["route_id"]}
    return {**result, "status": result.get("state", result.get("status")),
            "route_id": result.get("route_id", action.get("route_id"))}
