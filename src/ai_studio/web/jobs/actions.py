"""Strict workbench action schema and delegation to the existing production gates."""
from __future__ import annotations

import math
from pathlib import Path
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


class StaleJob(ValueError):
    def __init__(self):
        super().__init__(_MESSAGES["stale_revision"])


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
        from ai_studio.web.actions.postprocess import validate
        validate(action)
    if action["type"] == "analysis_create":
        from ai_studio.web.actions.analysis import transcript_path
        transcript_path(action["transcript"])
    if action["type"] == "director_compose":
        from ai_studio.web.actions.director import selection_map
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


def classify(result):
    if not isinstance(result, dict):
        return "uncertain", None, error_for("dispatch_uncertain")
    clean = public_result(result)
    state = _RESULTS.get(clean.get("status"), "uncertain")
    code = {"blocked": "blocked", "failed": "failed", "needs_review": "review_required",
            "submitted": "submitted", "uncertain": "dispatch_uncertain"}.get(state)
    return state, clean, error_for(code) if code else None


def _validate_new_take(root, action, *, in_claim=False):
    from ai_studio.core.production import pipeline
    rows = pipeline._receipts(root, action["plan_id"], action["shot_id"])
    if in_claim:
        # Native render_shot already has its per-shot lock and created its new
        # started.json. Ignore exactly that new, before-dispatch receipt only.
        if not rows or rows[-1]["status"] != "interrupted_before_dispatch":
            raise StaleJob()
        rows.pop()
    if (not rows or rows[-1]["attempt_id"] != action["attempt_id"]
            or rows[-1]["status"] not in {"rendered", "failed"}):
        raise StaleJob()


class _BoundVisualClient:
    """Recheck the frontend's authored revision under the native dispatch claim."""
    def __init__(self, root, action):
        self.root, self.action, self._api = root, action, None

    def _guard(self, *, latest=False):
        _verify_boundary(self.root, self.action)
        if latest and self.action["type"] == "production_new_take":
            _validate_new_take(self.root, self.action, in_claim=True)

    def _local(self):
        if self._api is None:
            from ai_studio.core.production.routing import LocalVisualClient
            self._api = LocalVisualClient()
        return self._api

    def capabilities(self):
        self._guard(latest=True)
        return self._local().capabilities()

    def upload_image(self, path):
        self._guard(latest=True)
        return self._local().upload_image(path)

    def submit(self, graph):
        # The native durable adapter has just recorded its dispatch intent, so
        # that receipt is now "unconfirmed"; check the prior attempt in earlier
        # capabilities/upload hooks, and again guard raw bytes here.
        self._guard()
        return self._local().submit(graph)

    def wait(self, job):
        return self._local().wait(job)

    def read_output(self, entry):
        self._guard()
        data = self._local().read_output(entry)
        self._guard()
        return data


def _verify_boundary(root, action):
    from ai_studio.web.actions.boundary import preflight_mutation
    from .records import require_revision
    require_revision(root, action)
    preflight_mutation(root, action["type"])
    require_revision(root, action)


def _recovery_client(base, root, action):
    class RevisionBoundHistory(base):
        def __init__(self):
            self.prefix = None
            self._connected = False

        def lookup(self, job):
            _verify_boundary(root, action)
            if not self._connected:
                super().__init__()
                self._connected = True
            history = super().lookup(job)
            _verify_boundary(root, action)
            return history

        def read_output(self, entry):
            _verify_boundary(root, action)
            data = super().read_output(entry)
            _verify_boundary(root, action)
            return data

    return RevisionBoundHistory()


def execute(root: Path, action: dict):
    """Dispatch one allowlisted action, never accept a free-form command."""
    from .records import require_revision
    require_revision(root, action)
    kind = action["type"]
    if kind in {"production_render", "production_new_take"}:
        from ai_studio.core.production.pipeline import render_shot
        if kind == "production_new_take":
            _validate_new_take(root, action)
        return render_shot(root, action["shot_id"], action["plan_id"],
                           new_take=(kind == "production_new_take"), client=_BoundVisualClient(root, action))
    if kind == "production_recover":
        from ai_studio.core.production.durable import HistoryClient
        from ai_studio.core.production.shot_recovery import recover_shot
        return recover_shot(root, action["shot_id"], action["attempt_id"], action["plan_id"],
                            client=_recovery_client(HistoryClient, root, action))
    if kind == "asset_render_plan":
        from ai_studio.core.asset_tasks.render import plan_asset_render
        return plan_asset_render(root, action["task_id"])
    if kind == "asset_render":
        from ai_studio.core.asset_tasks.render import render_asset
        return render_asset(root, action["task_id"], action["render_plan_id"], client=_BoundVisualClient(root, action))
    if kind == "asset_recover":
        from ai_studio.core.asset_tasks.recovery import LocalHistoryClient
        from ai_studio.core.asset_tasks.render import recover_asset
        return recover_asset(root, action["task_id"], action["attempt_id"], action["render_plan_id"],
                             client=_recovery_client(LocalHistoryClient, root, action))
    raise ValueError("不支持的原生任务")
