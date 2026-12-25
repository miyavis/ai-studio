"""Fail-closed workbench boundary before calling the existing local CLI core."""
from __future__ import annotations

from ai_studio.web.reads import paths

no_nested = paths.reject_nested


def authored_state(root):
    """One metadata-only scan of existing project evidence; no silent partial reads."""
    from ai_studio.web.reads.model import _observed

    root = paths.root_dir(root)
    project, revision = paths.document(root, "project.json")
    state, problems = _observed(root, project, revision)
    if problems:
        raise paths.ReadBoundary("工程含不安全、不可读或超限的输入或账本记录")
    return revision, state


def checked_file(root, relative, *, missing_ok=False):
    no_nested(root, relative)
    try:
        return paths.checked(root, relative)
    except FileNotFoundError:
        if not missing_ok:
            raise
        return None


def read_bytes(root, relative, limit):
    no_nested(root, relative)
    with paths.stream(root, relative, limit=limit) as (handle, info):
        raw = handle.read(limit + 1)
        if len(raw) != info.st_size:
            raise paths.ReadBoundary("工程输入读取时发生变化")
        return raw
