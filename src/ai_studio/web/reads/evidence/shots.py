"""Legacy shot and anchor identification for read-only evidence."""
from __future__ import annotations


from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.review import quality
from ai_studio.core.review.storyboard import _ordered_shots


def shot_at(project, shot_id, *, anchor=False):
    storage.fail(type(shot_id) is int and (1 <= shot_id < 2**63 or anchor and shot_id == 0),
                 'shot_id 无效')
    shots = _ordered_shots(project)
    if anchor:
        storage.fail(shot_id == 0, 'anchor 的 shot_id 必须是 0')
        return None
    for shot in shots:
        if shot['shot_id'] == shot_id:
            return shot
    raise ValueError('工程中不存在该镜头')


def _anchor_bootstrap(project):
    from ai_studio.core.comfy.runner.image_plan import _pick_bootstrap_anchor_sid

    if project.get('character_ref_image'):
        return None
    anchor = str(project.get('character_anchor') or '').strip()
    shots = [shot for shot in _ordered_shots(project) if quality._uses_global_reference(project, shot)]
    return _pick_bootstrap_anchor_sid(shots, anchor) if shots else None
