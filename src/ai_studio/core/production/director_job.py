"""The shared, read-only entry point and explicit director production actions."""
from __future__ import annotations

import json
import sys

from ai_studio.core.asset_tasks.gate import load_project
from . import pipeline as p
from .director_compose import compose
from .director_phase import advance, reopen, settings

__all__ = ["director_status", "advance", "reopen", "compose", "launcher"]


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


def launcher(kind):
    """Keep path discovery in the BAT wrappers, never run the legacy pipeline."""
    from ai_studio.core.comfy.client import BASE_DIR, resolve_target_dir

    argv = sys.argv
    run_id = None
    # Legacy launchers remain read-only unless an exact authorized run is
    # explicitly supplied together with an explicit project path.
    if len(argv)==4 and argv[2]=="--run-id" and not argv[1].startswith("-"):
        run_id=argv[3]
        argv=argv[:2]
    if len(argv) > 2 or len(argv) == 2 and argv[1].startswith("-"):
        error = f"用法：python -m ai_studio.cli.run_{kind} [工程路径]（统一导演审批：ai_studio.cli.production）"
        if "--confirm-voice" in argv:
            error += "；旧 --confirm-voice 不会审批导演台原声，请在 production.dialogue 明确绑定批准音轨及哈希。"
        print(json.dumps({"status": "blocked", "error": error}, ensure_ascii=False))
        return 1
    try:
        folder = BASE_DIR / "projects" / kind
        root = resolve_target_dir(argv, folder, str(folder.relative_to(BASE_DIR) / "项目名" / "project.json"))
        if run_id is None:
            result = director_status(root, kind=kind)
        else:
            from ai_studio.core.project.decision import read_authorization
            from ai_studio.core.production.runner import run
            auth=read_authorization(root,run_id,active=True)
            if auth["spec"]["kind"]!=kind:
                raise ValueError("启动器与作品级委托类型不符")
            result=run(root,run_id)
    except (ValueError, RuntimeError, TypeError, OSError, KeyError) as exc:
        result = {"status": "blocked", "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if result["status"] in {"blocked", "migration_required", "waiting", "paused", "needs_choice", "needs_decision", "interrupted"} else 0
