"""Freeze an explicit formal storyboard review without running a media pipeline."""
from __future__ import annotations

import json

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.review import quality
from ai_studio.core.review.storyboard import _ordered_shots, prepare_formal_storyboard

from .boundary import checked_optional
from .project import ActionConflict, assert_revision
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


def storyboard_review(root, project, action):
    shots, durations, timing_state = _review_inputs(root, project)
    observed = {}

    def guard(snapshot):
        assert_revision(root, action['revision'])
        storage.fail(storage.version(root, 'output/镜头时长.json') == timing_state,
                     '实际镜长审核期间已变化，请刷新')
        _verify_sources(root, project, shots)
        observed['snapshot'] = snapshot

    status = 'approved'
    try:
        quality.ensure_storyboard_review(project, root, durations, guard=guard)
    except quality.QualityPending as exc:
        # Core uses QualityPending for both a successful freeze and lock contention.
        # Only return a review when the core ran the input guard and published it.
        if 'snapshot' not in observed:
            raise ActionConflict(str(exc)) from exc
        status = 'needs_review'
    snapshot = observed.get('snapshot')
    storage.fail(snapshot is not None, '没有正式分镜审核证据')
    assert_revision(root, action['revision'])
    storage.fail(storage.version(root, 'output/镜头时长.json') == timing_state,
                 '正式分镜冻结期间实际镜长变化，请重新审核')
    fresh = prepare_formal_storyboard(project, root, durations)
    storage.fail(fresh.record == snapshot.record, '正式分镜冻结期间有输入变化，请重新审核')
    pending = 'output/review/quality/storyboard-preview.json'
    checked_optional(root, pending)
    storage.fail(json.loads(storage.bounded(root, pending, 16 << 10)) == snapshot.record,
                 '当前没有可用的正式分镜快照')
    snapshot.verify()
    timeline = json.loads(snapshot.documents['timeline.json'])
    folder = snapshot.folder.relative_to(root).as_posix()
    media = [{
        'path': f'{folder}/{shot["image"]}', 'sha256': shot['approved_image_sha256'],
        'kind': 'image', 'name': f'镜头 {shot["shot_id"]}',
    } for shot in timeline['shots']]
    from ai_studio.web.reads.model import _scrub
    return {'status': status, 'review_id': snapshot.review_id, 'review_path': f'{folder}/index.html',
            'evidence': {'complete': True, 'media': media,
                         'facts': {'review_id': snapshot.review_id, 'timeline': _scrub(timeline, root)}}}
