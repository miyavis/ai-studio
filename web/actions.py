"""Narrow Workbench command dispatch. This module never submits jobs or runs commands."""
from __future__ import annotations

from pathlib import Path

from core.asset_tasks.commands import candidate_action
from core.asset_tasks.ledger import storage
from core.production import pipeline
from core.review import quality
from core.review.storyboard import FORMAL_OUTPUT, _ordered_shots

from .action_boundary import checked_optional, preflight_mutation
from .action_edits import edit_asset_task, edit_shot
from .action_evidence import asset_evidence, production_evidence
from .action_project import ActionConflict, REGISTRY_CLAIM, assert_revision, parse_project, project_bytes
from .action_quality import approve_existing_reference, check_reference_paths, quality_action
from .job_records import PROJECT_CLAIM


__all__ = ['ActionConflict', 'execute_action']

_ASSET_ID = {'task_id', 'attempt_id'}
_ACTIONS = {
    'edit_shot': ({'shot_id', 'fields'}, set()),
    'edit_asset_task': ({'task_id', 'fields'}, set()),
    'quality_select': ({'stage', 'shot_id', 'candidate_id', 'context', 'request_attempt',
                        'candidate_attempt', 'sha256'}, {'from_history'}),
    'quality_retry': ({'stage', 'shot_id', 'request_attempt', 'reason', 'count'}, {'seed'}),
    'quality_approve_reference': ({'path', 'sha256'}, set()),
    'asset_review': (_ASSET_ID, set()),
    'asset_approve': (_ASSET_ID | {'approval_id'}, set()),
    'asset_promote': (_ASSET_ID | {'approval_id', 'apply'}, {'supersede'}),
    'production_review': ({'plan_id'}, set()),
    'production_approve': ({'plan_id'}, set()),
    'storyboard_review': (set(), set()),
    'storyboard_approve': ({'review_id'}, set()),
    'postprocess_plan': ({'export_id', 'profile', 'fps', 'method', 'destination'}, set()),
    'soundtrack_import_asset': ({'asset_id', 'path', 'sha256', 'authorized', 'series'}, set()),
    'soundtrack_import_candidate': ({'asset_id', 'candidate_id', 'sha256', 'authorized'}, set()),
    'soundtrack_approve_asset': ({'asset_id', 'sha256'}, set()),
    'soundtrack_approve': ({'plan_id'}, set()),
    'edit_soundtrack': ({'settings'}, set()),
    'analysis_apply': ({'analysis_id', 'fields'}, set()),
    'music_import': ({'path', 'sha256', 'mode', 'authorized'}, set()),
    'music_abandon': ({'candidate_id', 'pending_sha256', 'checked_queue_history', 'reason'}, set()),
    'music_approve': ({'candidate_id', 'sha256', 'replace', 'expected_approval_id'}, set()),
    'music_timeline_approve': ({'timeline_id'}, set()),
    'edit_music_recipe': ({'fields', 'route_id', 'mode'}, set()),
    'edit_music_timeline': ({'fields', 'approval_id'}, set()),
    'director_init': ({'kind'}, set()),
    'director_advance': ({'plan_id', 'selection'}, set()),
    'director_reopen': (set(), set()),
}


def _asset(root, action):
    operation = action['type'].removeprefix('asset_')
    task_id = storage.ident(action['task_id'], 64, 'task_id')
    attempt_id = storage.ident(action['attempt_id'], 32, 'attempt_id')
    approval_id = action.get('approval_id')
    if operation != 'review':
        storage.ident(approval_id, 64, 'approval_id')
    apply, supersede = action.get('apply', False), action.get('supersede', False)
    storage.fail(type(apply) is bool and type(supersede) is bool, 'apply/supersede 必须为布尔值')
    storage.fail(not supersede or apply, 'supersede 须明确应用登记')
    result = candidate_action(root, task_id, attempt_id, operation, approval_id,
                              apply=apply, supersede=supersede, expected_project_sha256=action['revision'])
    if operation == 'review':
        result['evidence'] = asset_evidence(root, result, action)
    return result


def _dispatch(root, project, raw, action):
    kind = action['type']
    if kind in {'music_import', 'music_abandon', 'music_approve', 'music_timeline_approve', 'edit_music_timeline', 'edit_music_recipe'}:
        from .action_music import execute
        return execute(root, project, raw, action)
    if kind == 'postprocess_plan':
        from .action_postprocess import plan_action
        return plan_action(root, action)
    if kind.startswith('soundtrack_') or kind == 'edit_soundtrack':
        from .action_soundtrack import execute
        return execute(root, project, raw, action)
    if kind == 'analysis_apply':
        from .action_analysis import apply
        return apply(root, action)
    if kind == 'edit_shot':
        return edit_shot(root, project, raw, action)
    if kind == 'edit_asset_task':
        return edit_asset_task(root, project, raw, action)
    if kind == 'quality_approve_reference':
        return approve_existing_reference(root, project, action)
    if kind.startswith('quality_'):
        return quality_action(root, project, action)
    if kind.startswith('asset_'):
        return _asset(root, action)
    if kind.startswith('production_'):
        pid = storage.ident(action['plan_id'], 64, 'plan_id')
        for filename in ('plan.json', 'index.html', 'approval.json'):
            storage.checked(root, f'output/production/reviews/{pid}/{filename}')
        result = pipeline.review_project(root, pid, approve=(kind == 'production_approve'))
        if kind == 'production_review':
            result['evidence'] = production_evidence(root, pid, action['revision'])
        return {**result, 'review_path': result['path']}
    if kind == 'storyboard_review':
        from .action_storyboard import storyboard_review
        return storyboard_review(root, project, action)
    rid = storage.ident(action['review_id'], 64, 'review_id')
    check_reference_paths(root, project, _ordered_shots(project))
    for name in ('storyboard.json', 'storyboard-preview.json'):
        storage.checked(root, f'output/review/quality/{name}')
    storage.checked(root, 'output/镜头时长.json')
    page = f'{FORMAL_OUTPUT.as_posix()}/{rid}/index.html'
    storage.checked(root, page)
    quality.approve_storyboard(project, root, rid, guard=lambda: assert_revision(root, action['revision']))
    return {'status': 'approved', 'review_id': rid, 'review_path': page}


def execute_action(project: Path, action: dict) -> dict:
    """Execute one known write against the revision displayed in the frontend."""
    storage.fail(isinstance(action, dict) and isinstance(action.get('type'), str)
                 and action['type'] in _ACTIONS, '未知工作台操作')
    kind = action['type']
    required, optional = _ACTIONS[kind]
    required = required | {'type', 'revision'}
    storage.fail(required <= action.keys() <= required | optional, '工作台操作必要字段缺失或包含额外字段')
    revision = storage.ident(action['revision'], 64, 'project revision')
    root = storage.root_path(project)
    assert_revision(root, revision)
    checked_optional(root, PROJECT_CLAIM + '/claim.lock')
    if kind.startswith('director_'):
        # Native director operations claim both Project and Registry and recheck
        # the applicable plan/revision; never nest either lock in Web.
        from .action_director import execute
        preflight_mutation(root, kind, project=parse_project(assert_revision(root, revision)))
        result = execute(root, action)
        return {**result, 'revision': storage.sha(project_bytes(root))}
    with storage.claim(root, PROJECT_CLAIM, create=True) as idle:
        if not idle:
            raise ActionConflict('本工程有作业或操作正在运行，请刷新并稍后重试')
        raw = assert_revision(root, revision)
        current = parse_project(raw)
        preflight_mutation(root, kind, project=current)
        apply = kind == 'asset_promote' and action['apply'] is True
        if apply:
            # Core assembles and writes the registration under REGISTRY_CLAIM itself.
            assert_revision(root, revision)
            result = _asset(root, action)
            return {**result, 'revision': storage.sha(project_bytes(root))}
        checked_optional(root, REGISTRY_CLAIM + '/claim.lock')
        with storage.claim(root, REGISTRY_CLAIM, create=True) as acquired:
            if not acquired:
                raise ActionConflict('工程登记或修改正在执行，请刷新并稍后重试')
            raw = assert_revision(root, revision)
            try:
                result = _dispatch(root, current, raw, action)
            except quality.QualityConflict as exc:
                raise ActionConflict(str(exc)) from exc
            if kind not in ('edit_shot', 'edit_asset_task', 'edit_music_timeline', 'edit_music_recipe', 'analysis_apply', 'edit_soundtrack'):
                assert_revision(root, revision)
                return {**result, 'revision': revision}
            return {**result, 'revision': storage.sha(project_bytes(root))}
