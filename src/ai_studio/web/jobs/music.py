"""Music workbench receipts bind a native accepted task, never a guessed queue entry."""
from __future__ import annotations

import re

from ai_studio.core.asset_tasks.ledger import storage

from . import records
from .boundaries import checked_file

_ROUTE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
_PROMPT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")


def validate(action):
    from ai_studio.core.music.config import MODES
    if action["type"] == "music_recover":
        storage.ident(action["candidate_id"], 32, "candidate ID")
        return
    route = action["route_id"]
    if not isinstance(route, str) or not _ROUTE.fullmatch(route):
        raise ValueError("需要受支持的音乐模型 ID")
    if not isinstance(action["mode"], str) or action["mode"] not in MODES:
        raise ValueError("不支持的音频用途")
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
