"""Verified legacy still candidate selection and request-bound retries."""
from __future__ import annotations

import json
import re

from ai_studio.core.asset_tasks.gate import require_legacy_asset_tasks_safe
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.cache.render import stable_seed, workflow_signature
from ai_studio.core.comfy.client import BASE_DIR
from ai_studio.core.review import quality
from ai_studio.core.review.storyboard import _ordered_shots

from .boundary import checked_optional
from .edits import _anchor_bootstrap, shot_at
from .project import ActionConflict, assert_revision


_CANDIDATE = re.compile(r'a[0-9]+-v[0-2]-[0-9]+-[a-f0-9]{10}-[a-f0-9]+\Z')


def require_legacy_quality(project):
    require_legacy_asset_tasks_safe(project)
    prod = project.get('production')
    storage.fail(not isinstance(prod, dict) or prod.get('enabled') is not True,
                 '已启用正式生产，请使用计划审核或素材 DAG，不能走旧候选入口')
    storage.fail(quality.enabled(project), '本工程未启用旧候选质量模式')


def check_reference_paths(root, project, shots):
    # The legacy CLI permits arbitrary absolute and repo-relative references.
    # The Workbench confines approval results and all their source media to this project.
    for value in [project.get('character_ref_image'), *(s.get('visual_ref_image') for s in shots)]:
        if value:
            storage.fail(checked_optional(root, storage.relative(value)).is_file(),
                         '网页审核仅接受存在的工程内参考图')
    registry = project.get('visual_assets') or {}
    if isinstance(registry, dict):
        for group in ('characters', 'scenes'):
            cards = registry.get(group)
            if isinstance(cards, dict):
                for card in cards.values():
                    if isinstance(card, dict) and isinstance(card.get('references'), list):
                        for ref in card['references']:
                            value = ref.get('path') if isinstance(ref, dict) else ref
                            if value:
                                checked_optional(root, storage.relative(value))


def _strict_stage(store, stage, sid, ident=None):
    base = store.stage_dir(stage, sid).relative_to(store.root).as_posix()
    for filename in ('request.json', 'context.json', 'selected.json'):
        rel = f'{base}/{filename}'
        if checked_optional(store.root, rel).is_file():
            storage.fail(storage.version(store.root, rel)[2] <= 16 << 10, '候选状态记录过大')
    if ident is not None:
        storage.fail(isinstance(ident, str) and len(ident) <= 100 and _CANDIDATE.fullmatch(ident),
                     '候选 ID 无效')
        rel = f'{base}/{ident}/candidate.json'
        if checked_optional(store.root, rel).is_file():
            storage.fail(storage.version(store.root, rel)[2] <= 1 << 20, '候选记录过大')
        formats = quality.VIDEO_EXTS if stage == 'video' else quality.IMAGE_EXTS
        for suffix in formats:
            path = f'{base}/{ident}/asset{suffix}'
            if checked_optional(store.root, path).is_file():
                storage.fail(storage.version(store.root, path)[2] <= (512 if stage == 'video' else 64) << 20,
                             '候选媒体超出大小限制')
    return base


def _selected(store, stage, sid):
    base = _strict_stage(store, stage, sid)
    marker = f'{base}/selected.json'
    if not checked_optional(store.root, marker).is_file():
        return None
    current = json.loads(storage.bounded(store.root, marker, 16 << 10))
    selected_id = current.get('id') if isinstance(current, dict) else None
    if selected_id is None:
        return None
    _strict_stage(store, stage, sid, selected_id)
    return store.selected(stage, sid)


def _verify_still(store, project, shot, row):
    root, stage, sid = store.root, row['stage'], row['shot_id']
    params = row.get('params')
    storage.fail(isinstance(params, dict) and params.get('mode') in ('mv', 'comic')
                 and isinstance(params.get('render'), dict) and params['render'],
                 '候选缺少可复验的实际渲染参数，请重新生成')
    mode = params['mode']
    wf = BASE_DIR / 'workflows' / 'image' / f't2i_{mode}_api.json'
    wf_sig = workflow_signature(wf)
    storage.fail(bool(wf_sig), '当前配方文件缺失')
    keyframes = root / 'keyframes'
    anchor_ref = None
    if stage == 'anchor':
        storage.fail(shot is not None and not project.get('character_ref_image'),
                     '当前工程没有可用自动定妆镜头，请从核心重新规划')
    elif stage == 'tail':
        opening = _selected(store, 'image', sid)
        storage.fail(opening is not None, '依赖的已选首帧已失效')
        _verify_still(store, project, shot, opening)
        checked_optional(root, f'keyframes/{sid:03d}.png')
    else:
        if quality._uses_global_reference(project, shot):
            anchor_ref = checked_optional(root, storage.relative(
                project.get('character_ref_image') or 'character_ref.png'))
            checked_optional(root, 'output/review/quality/anchor/approved-reference.json')
            storage.fail(store.reference_approved(anchor_ref), '定妆图审批已失效')
            if not project.get('character_ref_image'):
                _strict_stage(store, 'anchor', 0)
            if not project.get('character_ref_image') and store.current('anchor', 0) is not None:
                anchor_row = _selected(store, 'anchor', 0)
                storage.fail(anchor_row is not None and quality.digest(anchor_ref) == anchor_row['sha256'],
                             '正式定妆图与当前选片不一致')
                boot = _anchor_bootstrap(project)
                anchor_shot = shot_at(project, boot) if boot is not None else None
                _verify_still(store, project, anchor_shot, anchor_row)
        if stage == 'image':
            preview = _selected(store, 'preview', sid)
            storage.fail(preview is not None, '依赖的已选预览已失效')
            _verify_still(store, project, shot, preview)
    _, context, base_seed, expected, _, _, _ = quality._frame_context(
        project, shot, keyframes, mode, stage, store, wf_sig, anchor_ref)
    storage.fail(context == row['context'] and storage.encoded(expected) == storage.encoded(
        {key: params[key] for key in expected if key in params}),
        '候选的提示词、配方、种子或上游素材已变化，请重新生成后审核')
    storage.fail(params['render'].get('seed') == row['seed'], '候选实际渲染种子不匹配')
    _check_seed(store, row, base_seed)
    path = row['path'].relative_to(root).as_posix()
    storage.image(root, {'path': path, 'sha256': row['sha256']})


def _check_seed(store, row, base_seed):
    stage, sid = row['stage'], row['shot_id']
    attempt, slot, seed = row.get('attempt'), row.get('slot'), row.get('seed')
    storage.fail(type(attempt) is int and attempt >= 0 and type(slot) is int and 0 <= slot < 3
                 and type(seed) is int,
                 '候选实际种子或尝试记录无效')
    request = store.request(stage, sid)
    if attempt == request['attempt']:
        expected_seed = request['seed']
        if expected_seed is None:
            expected_seed = (base_seed if attempt == 0 and slot == 0 else
                             stable_seed('quality-variant', base_seed, stage, sid, attempt, slot))
        storage.fail(slot < request['count'] and seed == expected_seed and row.get('reason') == request['reason'],
                     '候选不符合当前尝试的种子、插槽或原因')

def _request_attempt(action):
    attempt = action['request_attempt']
    storage.fail(type(attempt) is int and 0 <= attempt < 2**63 - 1, 'request_attempt 无效')
    return attempt


def approve_existing_reference(root, project, action):
    require_legacy_quality(project)
    expected_path = storage.relative(project.get('character_ref_image') or 'character_ref.png')
    actual_path = storage.relative(action['path'])
    storage.fail(actual_path == expected_path, '只能批准当前声明的工程定妆图或默认 character_ref.png')
    pin = {'path': actual_path, 'sha256': storage.ident(action['sha256'], 64, '定妆图 SHA-256')}
    path = checked_optional(root, actual_path)
    store = quality.CandidateStore(root)
    _strict_stage(store, 'anchor', 0)

    def guard(record):
        assert_revision(root, action['revision'])
        if not project.get('character_ref_image'):
            storage.fail(store.current('anchor', 0) is None and store.request('anchor', 0)['attempt'] == 0,
                         '自动生成的定妆图必须通过候选选择和晋升，不能作为手动参考图批准')
        if record['sha256'] != pin['sha256'] or record['path'] != str(path.resolve()):
            raise ActionConflict('定妆图文件已变化，请重新查看后批准')
        storage.image(root, pin)

    store.approve_reference(path, guard=guard, reset_selections=True)
    return {'status': 'approved', 'reference': pin}


def quality_action(root, project, action):
    require_legacy_quality(project)
    stage, sid = action['stage'], action['shot_id']
    storage.fail(stage in quality.STAGES, '候选阶段无效')
    shot = shot_at(project, sid, anchor=(stage == 'anchor'))
    store = quality.CandidateStore(root)
    expected_attempt = _request_attempt(action)
    _strict_stage(store, stage, sid)
    if stage == 'anchor':
        storage.fail(not project.get('character_ref_image'), '外部定妆图不能通过候选操作覆盖')
        boot = _anchor_bootstrap(project)
        storage.fail(boot is not None, '当前工程没有可用自动定妆镜头')
        shot = shot_at(project, boot)

    def current_revision():
        assert_revision(root, action['revision'])

    def check_attempt(request):
        if request['attempt'] != expected_attempt:
            raise ActionConflict('候选请求版本已变化，请刷新后重试')

    if action['type'] == 'quality_retry':
        def guard():
            current_revision()
            check_attempt(store.request(stage, sid))

        request = store.retry(stage, sid, action['reason'], action['count'], action.get('seed'), guard=guard)
        return {'status': 'retry_registered', 'stage': stage, 'shot_id': sid, 'request': request,
                'request_attempt': request['attempt']}

    check_reference_paths(root, project, _ordered_shots(project))
    cid = action['candidate_id']
    _strict_stage(store, stage, sid, cid)
    context = storage.ident(action['context'], 24, '候选 context')
    sha256 = storage.ident(action['sha256'], 64, '候选 SHA-256')
    ca = action['candidate_attempt']
    storage.fail(type(ca) is int and 0 <= ca <= expected_attempt, 'candidate_attempt 无效')
    history = action.get('from_history', False)
    storage.fail(type(history) is bool, 'from_history 必须是布尔值')

    def guard(row, active, request):
        current_revision()
        check_attempt(request)
        if (active.get('context'), row['context'], row['attempt'], row['sha256']) != (context, context, ca, sha256):
            raise ActionConflict('候选证据已变化，请刷新并查看图像后重新选择')
        try:
            if stage == 'video':
                from .video import verify_video
                _check_seed(store, row, verify_video(store, project, shot, row, _verify_still, _selected))
            else:
                _verify_still(store, project, shot, row)
        except (ValueError, OSError, RuntimeError) as exc:
            raise ActionConflict(str(exc)) from exc
        current_revision()

    try:
        row = store.select(stage, sid, cid, from_history=history, guard=guard)
    except quality.QualityConflict as exc:
        raise ActionConflict(str(exc)) from exc
    return {'status': 'selected', 'candidate_id': row['id'], 'context': row['context'],
            'sha256': row['sha256'], 'candidate_attempt': row['attempt'],
            'request_attempt': expected_attempt, 'stage': stage, 'shot_id': sid}
