"""Historical director receipt selection validation."""
from __future__ import annotations

from ai_studio.core.asset_tasks.ledger import storage


def selection_map(selection):
    if not isinstance(selection, dict) or not 1 <= len(selection) <= 2048:
        raise ValueError("需为每个正式镜头明确选择一个候选")
    for shot, attempt in selection.items():
        if (not isinstance(shot, str) or not 1 <= len(shot) <= 10 or not shot.isascii()
                or not shot.isdecimal() or shot.startswith("0") or int(shot) >= 2**31):
            raise ValueError("镜号必须为规范的正整数")
        storage.ident(attempt, 32, "attempt ID")
    return selection
