"""Historical song-analysis observation and receipt validation."""
from __future__ import annotations


from ai_studio.web.reads import paths as read_paths


def transcript_path(value):
    if value is None:
        return None
    rel = read_paths.relative(value)
    if not rel.lower().endswith(".json") or not read_paths._scope(rel, set()):
        raise ValueError("仅允许工程素材或 output 内的常规 JSON 转录文件")
    return rel


def analysis_view(root, problems):
    if "music_analysis" in problems:
        return {"status": "blocked", "analyses": [], "reason": "分析账本不能安全读取"}
    from ai_studio.core.music_analysis import analysis_status

    try:
        return analysis_status(root)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return {"status": "blocked", "analyses": [], "reason": "当前音乐分析草稿不可用"}
