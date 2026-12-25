"""Explicit, offline song-analysis draft operations."""
from __future__ import annotations

from ai_studio.core.asset_tasks.ledger import storage

from ai_studio.web.reads import paths as read_paths
from .project import assert_revision

FIELDS = {"sections", "phrases", "markers", "captions"}


def transcript_path(value):
    if value is None:
        return None
    rel = read_paths.relative(value)
    if not rel.lower().endswith(".json") or not read_paths._scope(rel, set()):
        raise ValueError("仅允许工程素材或 output 内的常规 JSON 转录文件")
    return rel


def analyze_job(root, action):
    from ai_studio.core.music_analysis import analyze
    from ai_studio.web.jobs.actions import _verify_boundary

    def guard():
        _verify_boundary(root, action)

    source = transcript_path(action["transcript"])
    if source is not None:
        read_paths.reject_nested(root, source)
        read_paths.checked(root, source)
    guard()
    result = analyze(root, transcript=source, expected_revision=action["revision"], guard=guard)
    return {**result, "status": "ready"}


def apply(root, action):
    from ai_studio.core.music_analysis import apply_analysis

    assert_revision(root, action["revision"])
    ident = storage.ident(action["analysis_id"], 64, "analysis ID")
    fields = action["fields"]
    if (not isinstance(fields, list) or not fields or len(fields) > 4
            or any(not isinstance(name, str) or name not in FIELDS for name in fields)
            or len(set(fields)) != len(fields)):
        raise ValueError("只可明确选择需应用的分析草稿字段")
    return apply_analysis(root, ident, action["revision"], fields=fields, _project_claim_held=True)


def analysis_view(root, problems):
    if "music_analysis" in problems:
        return {"status": "blocked", "analyses": [], "reason": "分析账本不能安全读取"}
    from ai_studio.core.music_analysis import analysis_status

    try:
        return analysis_status(root)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return {"status": "blocked", "analyses": [], "reason": "当前音乐分析草稿不可用"}
