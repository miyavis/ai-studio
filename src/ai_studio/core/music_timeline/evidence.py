"""Review and verify project-local, immutable approvals of precise editorial evidence."""
from __future__ import annotations

import json
from pathlib import Path

from ai_studio.core.asset_tasks.ledger import storage

from .model import TimelineError, compile_timeline, is_music_timeline


_LEDGER = "output/music_timeline"
_MAX_PROJECT = 8 << 20
_MAX_MANIFEST = 2 << 20


def _unique(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise TimelineError(f"project.json 包含重复字段：{key}")
        values[key] = value
    return values


def _reject_constant(value):
    raise TimelineError(f"project.json 不允许非有限数字：{value}")


def _project_root(value):
    path = Path(value)
    if path.name == "project.json":
        if path.is_symlink():
            raise TimelineError("project.json 不能使用符号链接")
        path = path.parent
    return storage.root_path(path)


def _raw_project(root):
    return storage.bounded(root, "project.json", _MAX_PROJECT)


def _project(raw):
    project = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique,
                         parse_constant=_reject_constant)
    if not isinstance(project, dict):
        raise TimelineError("project.json 必须是对象")
    return project


def _selected_track(root):
    # Lazy import: reading non-opted-in projects does not load the music stack.
    from ai_studio.core.music import selected_track
    return selected_track(root, required=True)


def _capture(root, raw=None):
    raw = _raw_project(root) if raw is None else raw
    project = _project(raw)
    if not is_music_timeline(project):
        raise TimelineError("此项目未启用 production.timeline.mode=music")
    track = _selected_track(root)
    timeline = compile_timeline(project, track)
    if len(storage.encoded(timeline)) > _MAX_MANIFEST - 256:
        raise TimelineError("分镜审核证据超过 2 MiB，请拆分过长项目")
    if _raw_project(root) != raw:
        raise TimelineError("读取期间工程已变化；请重新规划")
    return timeline, raw


def _receipt_path(timeline_id):
    ident = storage.ident(timeline_id, 64, "timeline_id")
    return f"{_LEDGER}/approvals/{ident}.json"


def _receipt(timeline):
    return {"schema_version": 1, "decision": "approved", "timeline": timeline}


def _check_receipt(root, timeline):
    rel = _receipt_path(timeline["timeline_id"])
    if not storage.checked(root, rel).exists():
        return False
    if storage.bounded(root, rel, _MAX_MANIFEST) != storage.encoded(_receipt(timeline)):
        raise TimelineError("音乐分镜审批证据与当前时间轴不一致")
    return True


def plan_timeline(project_dir):
    """Read-only current review packet for the author; no GPU or state mutation."""
    root = _project_root(project_dir)
    return _capture(root)[0]


def timeline_status(project_dir):
    """Read-only inspection for the workbench and the agent."""
    try:
        root = _project_root(project_dir)
        raw = _raw_project(root)
        if not is_music_timeline(_project(raw)):
            return {"status": "disabled", "timeline": None}
        timeline, _ = _capture(root, raw)
        approved = _check_receipt(root, timeline)
        return {"status": "approved" if approved else "needs_approval", "timeline": timeline}
    except (OSError, ValueError, RuntimeError) as exc:
        return {"status": "blocked", "timeline": None, "reason": str(exc)}


def approve_timeline(project_dir, timeline_id):
    """Bind an explicit author approval to exactly one reviewed packet."""
    root = _project_root(project_dir)
    rel = _receipt_path(timeline_id)
    # Check before creating the lock directory on legacy/non-eligible input.
    timeline, raw = _capture(root)
    if timeline_id != timeline["timeline_id"]:
        raise TimelineError("当前时间轴已变化；重新核对 plan 后再批准")
    with storage.claim(root, _LEDGER, create=True) as acquired:
        if not acquired:
            raise TimelineError("另一个时间轴审批正在进行；请重试")

        def require_current():
            if _raw_project(root) != raw or _capture(root, raw)[0] != timeline:
                raise TimelineError("审批时工程或定稿音轨已变化；请重新核对")

        storage.publish(root, rel, storage.encoded(_receipt(timeline)), guard=require_current)
    return {"status": "approved", "timeline": timeline}


def require_approved_timeline(project_dir, *, expected_timeline_id=None):
    """Recheck before submitting, reusing or publishing any dependent asset."""
    root = _project_root(project_dir)
    timeline, raw = _capture(root)
    if expected_timeline_id is not None and expected_timeline_id != timeline["timeline_id"]:
        raise TimelineError("当前音乐分镜与计划不一致；请重新规划、审核与批准")
    if not _check_receipt(root, timeline):
        raise TimelineError("当前音乐分镜尚未批准；请核对 plan 并明确批准")
    if _raw_project(root) != raw:
        raise TimelineError("批准核验期间工程已变化；请重新规划")
    return timeline
