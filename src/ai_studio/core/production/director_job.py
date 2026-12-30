"""The shared, read-only entry point and explicit director production actions."""
from __future__ import annotations

from ai_studio.core.asset_tasks.gate import load_project
from . import pipeline as p
from .director_compose import compose
from .director_phase import advance, reopen, settings

__all__ = ["director_status", "advance", "reopen", "compose"]


def director_status(project_dir, *, kind=None):
    from ai_studio.core.asset_tasks.flows import plan_flow

    root, project, raw = load_project(project_dir)
    spec = settings(project)
    legacy_production = project.get("production")
    project_kind = legacy_production.get("kind") if isinstance(legacy_production, dict) else None
    revision = p._sha(raw)
    head = ["python", "-m", "ai_studio.cli.production", str(root)]
    if spec is None:
        suggestion = kind or (project_kind if project_kind in ("mv", "comic") else None)
        return {"status": "migration_required", "project_revision": revision, "kind": suggestion,
                "note": "旧入口不会执行旧版隐式生图、配音或视频；先预览导演配置，原产物不动。",
                "next_actions": [{"action": "preview_init", "argv": head + ["init", "--kind", suggestion or "<mv|comic>"]}]}
    if kind is not None and kind != project_kind:
        raise p.Blocked("启动器与此导演项目类型不匹配")
    flow = plan_flow(root)
    return {**flow, "director": spec, "project_revision": revision, "kind": project_kind,
            "entrypoint": "ai_studio.cli.production", "note": "只读取当前证据；不会自动提交任何生成作业。",
            "delivery_note": "批准每个镜头的候选后，首帧运行 advance，视频运行 compose；原素材不覆盖。"}
