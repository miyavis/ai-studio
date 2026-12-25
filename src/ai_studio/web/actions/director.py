"""Structured Web adapter for the same director commands exposed by ai_studio.cli.production."""
from __future__ import annotations

from ai_studio.core.asset_tasks.ledger import storage

from ai_studio.web.reads import paths as read_paths


def selection_map(selection):
    if not isinstance(selection, dict) or not 1 <= len(selection) <= 2048:
        raise ValueError("需为每个正式镜头明确选择一个候选")
    for shot, attempt in selection.items():
        if (not isinstance(shot, str) or not 1 <= len(shot) <= 10 or not shot.isascii()
                or not shot.isdecimal() or shot.startswith("0") or int(shot) >= 2**31):
            raise ValueError("镜号必须为规范的正整数")
        storage.ident(attempt, 32, "attempt ID")
    return selection


def destination_path(root, value):
    from .boundary import checked_optional

    rel = read_paths.relative(value)
    parts = rel.split("/")
    if len(parts) != 2 or parts[0] != "output" or not parts[1].lower().endswith(".mp4"):
        raise ValueError("成片必须导出为 output 下新建的 MP4 文件")
    if (parts[1].casefold().startswith(("shot_", "candidate", "_"))
            or not read_paths._scope(rel, set())):
        raise ValueError("成片名称不在工作台允许范围")
    target = checked_optional(root, rel)
    if target.exists():
        raise ValueError("成片目的文件已存在，请使用新名称")
    return rel


def execute(root, action):
    from .project import assert_revision

    assert_revision(root, action["revision"])
    if action["type"] == "director_init":
        from ai_studio.core.project.director_init import initialize
        from ai_studio.web.reads.model import _kind, load_project

        project, _ = load_project(root)
        kind = action["kind"]
        if kind not in ("mv", "comic") or kind != _kind(root, project):
            raise ValueError("初始化类型必须与项目一致")
        return initialize(root, kind, project_revision=action["revision"])
    if action["type"] == "director_advance":
        from ai_studio.core.production.director_phase import advance

        pid = storage.ident(action["plan_id"], 64, "production plan ID")
        return advance(root, pid, selection_map(action["selection"]))
    if action["type"] == "director_reopen":
        from ai_studio.core.production.director_phase import reopen
        return reopen(root, action["revision"])
    raise ValueError("不支持的导演台操作")


def compose_job(root, action):
    """Called only by JobManager while it owns the native project's actual lock."""
    from ai_studio.web.jobs.actions import _verify_boundary
    from ai_studio.core.production.director_compose import compose

    def guard():
        _verify_boundary(root, action)

    guard()
    rel = destination_path(root, action["destination"])
    result = compose(root, action["plan_id"], selection_map(action["selection"]), rel,
                     _project_claim_held=True, guard_external=guard)
    return {**result, "plan_id": action["plan_id"]}
