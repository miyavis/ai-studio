"""Read-only workbench job history; GPU dispatch belongs to the native CLI."""
from __future__ import annotations

from pathlib import Path

from . import records
from .monitor import monitor


def status(project: Path) -> list[dict]:
    from ai_studio.web.reads.paths import root_dir
    root = root_dir(project)
    records.project_bytes(root)
    from .progress import add_queue_progress
    rows = records.receipt_starts(root)[:100]
    views = [records.view(root, row) for row in rows]
    add_queue_progress(root, rows, views)
    return views


__all__ = ["status", "monitor"]
