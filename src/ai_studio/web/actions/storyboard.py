"""Read-only formal storyboard snapshot verification."""
from __future__ import annotations


from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.review import quality
from ai_studio.core.review.storyboard import _ordered_shots, prepare_formal_storyboard

from .quality import _selected, _verify_still, check_reference_paths, require_legacy_quality
from .video import _timings


def _review_inputs(root, project):
    require_legacy_quality(project)
    storage.fail(project['quality'].get('storyboard_review') is True, '本工程未启用正式分镜审核')
    shots = _ordered_shots(project)
    check_reference_paths(root, project, shots)
    durations, timing_state = _timings(root, shots)
    return shots, durations, timing_state


def _verify_sources(root, project, shots):
    store = quality.CandidateStore(root)
    for shot in shots:
        sid = shot['shot_id']
        row = _selected(store, 'image', sid) or _selected(store, 'preview', sid)
        storage.fail(row is not None, f'第 {sid} 镜缺少当前可验证的已选分镜图')
        _verify_still(store, project, shot, row)


def prepare_workbench_storyboard(root, project):
    """Read-only eligibility and exact formal snapshot; never create a review record."""
    shots, durations, timing_state = _review_inputs(root, project)
    _verify_sources(root, project, shots)
    snapshot = prepare_formal_storyboard(project, root, durations)
    storage.fail(storage.version(root, 'output/镜头时长.json') == timing_state,
                 '实际镜长审核期间已变化，请刷新')
    return snapshot
