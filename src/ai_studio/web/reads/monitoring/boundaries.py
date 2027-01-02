"""Fail-closed historical receipt path boundary."""
from __future__ import annotations

from ai_studio.web.reads import paths

no_nested = paths.reject_nested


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
