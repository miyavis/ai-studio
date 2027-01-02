"""Historical workbench receipt schema and public result projection."""
from __future__ import annotations

import math
import re

from ai_studio.core.asset_tasks.ledger import storage

FIELDS = {
    "production_render": {"shot_id", "plan_id"},
    "production_new_take": {"shot_id", "plan_id", "attempt_id"},
    "production_recover": {"shot_id", "plan_id", "attempt_id"},
    "asset_render_plan": {"task_id"},
    "asset_render": {"task_id", "render_plan_id"},
    "asset_recover": {"task_id", "attempt_id", "render_plan_id"},
    "quality_render_images": {"mode"},  # historical starts are readable, never dispatch
    "postprocess_render": {"export_id", "profile", "fps", "method", "destination", "plan_id"},
    "soundtrack_mix": {"plan_id"},
    "analysis_create": {"transcript"},
    "music_preflight": {"route_id", "mode", "seed"},
    "music_render": {"route_id", "mode", "seed", "confirm_original", "accept_license"},
    "music_recover": {"candidate_id"},
    "director_compose": {"plan_id", "selection", "destination"},
}
_BASE = {"type", "revision", "state_revision"}
_STRICT_IDS = {"revision": 64, "state_revision": 64, "plan_id": 64, "task_id": 64,
               "render_plan_id": 64, "attempt_id": 32, "render_id": 32, "candidate_id": 32, "analysis_id": 64, "export_id": 64}
_BACKEND_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}\Z")
_RESULTS = {
    "ready": "succeeded", "rendered": "succeeded", "candidate": "succeeded",
    "success": "succeeded", "needs_review": "needs_review",
    "blocked": "blocked", "disabled": "blocked", "interrupted_before_dispatch": "blocked",
    "failed": "failed", "submitted": "submitted", "unconfirmed": "uncertain",
    "pending": "uncertain", "uncertain": "uncertain", "interrupted": "uncertain",
    "mixed": "succeeded", "derived": "succeeded", "composed": "succeeded", "completed": "succeeded",
}
_MESSAGES = {
    "stale_revision": "工程或现有审批状态已变化。刷新工作台后核对并重试。",
    "review_required": "候选或审批待人工核对。请查看对应的现有账本。",
    "blocked": "未通过现有审批、输入或运行环境校验。请检查当前计划与原始账本。",
    "failed": "原生产流程报告失败。请检查原始任务回执与本机服务。",
    "dispatch_uncertain": "任务执行中断或回执缺失；请核对原任务账本和 ComfyUI 历史，不要重投。",
    "submitted": "只确认原作业已提交；请用原尝试 ID 恢复或查询，不要重投。",
}


def validate_action(action):
    if not isinstance(action, dict) or not isinstance(action.get("type"), str) or action["type"] not in FIELDS:
        raise ValueError("不支持的工作台后台任务")
    if set(action) != _BASE | FIELDS[action["type"]]:
        raise ValueError("任务参数不完整或含额外字段")
    for key, size in _STRICT_IDS.items():
        if key in action:
            storage.ident(action[key], size, key)
    if "shot_id" in action:
        _shot_id(action["shot_id"])
    if action["type"] == "quality_render_images" and action["mode"] not in ("mv", "comic"):
        raise ValueError("mode 必须是 mv 或 comic")
    if action["type"].startswith("music_"):
        from .music import validate
        validate(action)
    if action["type"] == "postprocess_render":
        from ai_studio.web.reads.evidence.postprocess import validate
        validate(action)
    if action["type"] == "analysis_create":
        from ai_studio.web.reads.evidence.analysis import transcript_path
        transcript_path(action["transcript"])
    if action["type"] == "director_compose":
        from ai_studio.web.reads.evidence.director import selection_map
        from ai_studio.web.reads.paths import relative
        selection_map(action["selection"])
        relative(action["destination"])
    return dict(action)


def _shot_id(sid):
    if type(sid) is not int or not 1 <= sid < 2**31:
        raise ValueError("shot_id 必须是正整数")
    return sid


def public_result(raw):
    """Forward useful verified identifiers only; never graph, prompt, paths or stderr."""
    result = {}
    for key, size in _STRICT_IDS.items():
        value = raw.get(key)
        if key not in _BASE and isinstance(value, str) and len(value) == size and re.fullmatch("[a-f0-9]+", value):
            result[key] = value
    route = raw.get("route_id")
    if isinstance(route, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", route):
        result["route_id"] = route
    reason = raw.get("preflight_reason")
    if isinstance(reason, str) and len(reason) <= 350 and route is not None:
        from ai_studio.web.reads.model import _ABS_PATH
        if not _ABS_PATH.search(reason):
            result["preflight_reason"] = reason
    status = raw.get("status")
    if isinstance(status, str) and status in _RESULTS:
        result["status"] = status
    for key in ("job_id", "prompt_id"):
        value = raw.get(key)
        if isinstance(value, str) and _BACKEND_ID.fullmatch(value):
            result["backend_job_id"] = value
            break
    else:
        value = raw.get("backend_job_id")
        if isinstance(value, str) and _BACKEND_ID.fullmatch(value):
            result["backend_job_id"] = value
    sid = raw.get("shot_id")
    if type(sid) is int and 1 <= sid < 2**31:
        result["shot_id"] = sid
    destination = raw.get("destination")
    if status in {"composed", "derived"} and isinstance(destination, str):
        from ai_studio.web.reads.paths import ReadBoundary, relative
        try:
            if relative(destination) == destination and destination.startswith("output/") and destination.count("/") == 1:
                result["destination"] = destination
        except ReadBoundary:
            pass
    elapsed = raw.get("wall_seconds")
    if type(elapsed) in (int, float) and 0 <= elapsed <= 86400 and math.isfinite(elapsed):
        result["wall_seconds"] = round(elapsed, 3)
    task = raw.get("task")
    if "task_id" not in result and isinstance(task, dict):
        value = task.get("task_id")
        if isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value):
            result["task_id"] = value
    return result


def error_for(code):
    return {"code": code, "message": _MESSAGES[code]}


def public_error(error):
    code = error.get("code") if isinstance(error, dict) else None
    return error_for(code) if isinstance(code, str) and code in _MESSAGES else None
