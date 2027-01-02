"""Historical derivative receipt validation and read-only status."""
from __future__ import annotations

from ai_studio.core.asset_tasks.ledger import storage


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


def postprocess_view(root, problems):
    if "postprocess" in problems:
        return {"status": "blocked", "exports": [], "derivatives": []}
    from ai_studio.core.postprocess import status

    try:
        return status(root)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return {"status": "blocked", "exports": [], "derivatives": []}
