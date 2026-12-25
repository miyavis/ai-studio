"""Safe explicit post-export planning and offline video derivative jobs."""
from __future__ import annotations

from ai_studio.core.asset_tasks.ledger import storage
from .director import destination_path
from .project import assert_revision


def validate(action):
    storage.ident(action["export_id"], 64, "export ID")
    if action["profile"] not in ("source", "1080p", "2k", "4k"):
        raise ValueError("不支持的成片分辨率")
    fps = action["fps"]
    if not (fps == "source" or type(fps) is int and fps in (48, 60)):
        raise ValueError("帧率必须为 source / 48 / 60")
    if action["method"] != ("lanczos" if fps == "source" else "motion"):
        raise ValueError("补帧方式需符合指定帧率")
    from ai_studio.web.reads.paths import relative
    relative(action["destination"])


def _kwargs(root, action):
    validate(action)
    return {"profile": action["profile"], "fps": action["fps"], "method": action["method"],
            "destination": destination_path(root, action["destination"])}


def plan_action(root, action):
    from ai_studio.core.postprocess import plan

    assert_revision(root, action["revision"])
    result = plan(root, action["export_id"], **_kwargs(root, action))
    assert_revision(root, action["revision"])
    return result


def render_job(root, action):
    from ai_studio.core.postprocess import render
    from ai_studio.web.jobs.actions import _verify_boundary

    def guard():
        _verify_boundary(root, action)

    guard()
    result = render(root, action["export_id"], plan_id=action["plan_id"],
                    _project_claim_held=True, guard_external=guard, **_kwargs(root, action))
    return result


def postprocess_view(root, problems):
    if "postprocess" in problems:
        return {"status": "blocked", "exports": [], "derivatives": []}
    from ai_studio.core.postprocess import status

    try:
        return status(root)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return {"status": "blocked", "exports": [], "derivatives": []}
