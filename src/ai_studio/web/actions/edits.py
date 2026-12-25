"""Allowlisted authored fields. Approvals remain exclusively in their core ledgers."""
from __future__ import annotations

from copy import deepcopy
import json
import math

from ai_studio.core.asset_tasks.dag import _digest, _identity, plan_asset_dag
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.project.schema import validate_project
from ai_studio.core.review import quality
from ai_studio.core.review.storyboard import _ordered_shots

from .project import ActionConflict, write_project


PROMPTS = frozenset(('keyframe_t2i_prompt', 'keyframe_end_t2i_prompt', 'h3_motion_prompt'))
ROUTE_NUMBERS = frozenset(('seed', 'width', 'height', 'control_strength',
                           'control_start_percent', 'control_end_percent'))
SHOT_FIELDS = PROMPTS | ROUTE_NUMBERS | {'duration', 'quality_seeds'}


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


def text_prompt(value, label):
    storage.fail(isinstance(value, str) and 0 < len(value) <= 8192 and bool(value.strip())
                 and all(ch.isprintable() or ch in '\t\r\n' for ch in value),
                 label + ' 必须为 1–8192 字的非空提示词')
    return value


def _number(value, lo, hi, label, *, integer=False, exclusive=False):
    valid = (type(value) is int if integer else type(value) in (int, float))
    storage.fail(valid and (lo < value if exclusive else lo <= value) and value <= hi
                 and (type(value) is int or math.isfinite(value)), f'{label} 超出范围或类型无效')
    return value


def _edit_numbers(root, project, shot, values):
    from ai_studio.core.production.routing import _classify, _CONTROL_SCALARS

    prod = project.get('production')
    storage.fail(isinstance(prod, dict) and prod.get('enabled') is True,
                 'seed、尺寸和控制强度只适用于已启用且含相应绑定的正式工作流；旧版种子请用 quality_seeds')
    opts = shot.get('production', {})
    storage.fail(isinstance(opts, dict), 'shot.production 必须是对象')
    category, _ = _classify(project, shot, prod, opts)
    routes = prod.get('routes', {})
    workflows = prod.get('workflows', {})
    storage.fail(isinstance(routes, dict) and isinstance(workflows, dict), '正式工作流注册无效')
    recipe = workflows.get(opts.get('workflow', routes.get(category, routes.get('default'))))
    storage.fail(isinstance(recipe, dict) and isinstance(recipe.get('bindings'), dict),
                 '当前正式路由没有可编辑的数值绑定')
    bindings = recipe['bindings']
    storage.fail(not (set(values) - bindings.keys()), '当前工作流没有绑定所选参数')
    graph_raw = storage.bounded(root, storage.relative(recipe.get('path')), 2 << 20)
    pin = recipe.get('sha256')
    storage.fail(isinstance(pin, str) and storage.sha(graph_raw) == pin.lower(),
                 '正式工作流 SHA-256 已变化，请重新固定版本')
    graph = json.loads(graph_raw.decode('utf-8-sig'))

    def find_binding(key):
        binding = bindings.get(key)
        fields = graph[binding['node']]['inputs']
        return fields, binding['input']

    for key, value in values.items():
        try:
            fields, field = find_binding(key)
            supported = (_CONTROL_SCALARS[key],) if key in _CONTROL_SCALARS else (
                ('seed', 'noise_seed') if key == 'seed' else (key,))
            storage.fail(field in fields and field in supported, '工作流参数绑定不正确')
        except (KeyError, TypeError) as exc:
            raise ValueError('工作流参数绑定无效') from exc
        if key == 'seed':
            _number(value, 0, 2**63 - 1, key, integer=True)
        elif key in ('width', 'height'):
            _number(value, 64, 2048, key, integer=True)
            storage.fail(value % 16 == 0, f'{key} 必须为 16 的倍数')
        elif key == 'control_strength':
            _number(value, 0, 10, key, exclusive=True)
        else:
            _number(value, 0, 1, key)
        (opts if key in opts else shot)[key] = value

    control_values = set(_CONTROL_SCALARS) & values.keys()
    if control_values:
        key = sorted(control_values)[0]
        default, _ = find_binding(key)
        effective = {}
        for label, port in _CONTROL_SCALARS.items():
            base = default.get(port, 0 if port == 'start_percent' else 1)
            effective[label] = (opts.get(label, shot.get(label, prod.get(label, base)))
                                if label in bindings else base)
        start = _number(effective['control_start_percent'], 0, 1, 'control_start_percent')
        end = _number(effective['control_end_percent'], 0, 1, 'control_end_percent')
        storage.fail(start < end, '控制区间必须满足 0 ≤ start < end ≤ 1')


def _validate(project, root):
    prod = project.get('production', {})
    formal = isinstance(prod, dict) and prod.get('enabled') is True
    # The common CLI schema requires a legacy H3 prompt for every shot.
    # Native still-only plans may omit it. Their editable values, timing and
    # DAG are checked against the native route contract independently.
    if formal:
        if all('h3_motion_prompt' in shot for shot in _ordered_shots(project)):
            validate_project(project)
    else:
        from ai_studio.core.comfy.client import CFG
        from ai_studio.core.comfy.h3_backend import select_h3_backend, select_mv_backend
        kind = project.get('production_kind')
        if project.get('mv_frame_mode') == 'fl2va' or kind == 'mv':
            _, video_mode = select_mv_backend(project, CFG)
            validate_project(project, video_mode=video_mode, production_kind='mv')
        elif kind in ('comic', 'animation') or 'h3_backend' in project:
            _, video_mode = select_h3_backend(project, CFG)
            validate_project(project, video_mode=video_mode, production_kind='comic')
        else:
            validate_project(project)
    dag = plan_asset_dag(project)
    storage.fail(dag['status'] != 'blocked', '素材 DAG 无效：' + '；'.join(dag['blocked_reasons']))
    if quality.enabled(project):
        from .quality import check_reference_paths
        check_reference_paths(root, project, _ordered_shots(project))
        quality.validate_quality_project(project, root)


def _anchor_bootstrap(project):
    from ai_studio.core.comfy.runner.image_plan import _pick_bootstrap_anchor_sid

    if project.get('character_ref_image'):
        return None
    anchor = str(project.get('character_anchor') or '').strip()
    shots = [shot for shot in _ordered_shots(project) if quality._uses_global_reference(project, shot)]
    return _pick_bootstrap_anchor_sid(shots, anchor) if shots else None


def _affected_stages(project, proposed, shot, updated):
    sid = shot['shot_id']
    shots = _ordered_shots(project)
    ids = [item['shot_id'] for item in shots]
    stages = quality.STAGES

    def downstream(stage):
        if stage == 'anchor':
            return {(stage, 0)} | {(other, ident) for other in stages[1:] for ident in ids}
        return {(other, sid) for other in stages[stages.index(stage):]}

    changed = set()
    storyboard = False
    if shot.get('keyframe_t2i_prompt') != updated.get('keyframe_t2i_prompt'):
        old_boot, new_boot = _anchor_bootstrap(project), _anchor_bootstrap(proposed)
        changes_anchor = old_boot != new_boot or sid in (old_boot, new_boot)
        changed |= downstream('anchor' if changes_anchor else 'preview')
        storyboard = True
    if shot.get('keyframe_end_t2i_prompt') != updated.get('keyframe_end_t2i_prompt'):
        changed |= downstream('tail')
    if shot.get('h3_motion_prompt') != updated.get('h3_motion_prompt'):
        changed |= downstream('video')
        storyboard = True
    if shot.get('duration') != updated.get('duration'):
        changed |= {('video', ident) for ident in ids if ident >= sid}
        storyboard = True
    previous_seeds, new_seeds = [row.get('quality_seeds') or {} for row in (shot, updated)]
    for stage in stages:
        if previous_seeds.get(stage) != new_seeds.get(stage):
            changed |= downstream(stage)
            storyboard |= stage in ('anchor', 'preview', 'image')
    return changed, storyboard


def edit_shot(root, project, raw, action):
    proposed = deepcopy(project)
    sid = action['shot_id']
    shot = shot_at(proposed, sid)
    fields = action['fields']
    storage.fail(isinstance(fields, dict) and fields and not (fields.keys() - SHOT_FIELDS),
                 'fields 包含不支持的镜头字段')
    for key, value in fields.items():
        if key in PROMPTS:
            shot[key] = text_prompt(value, key)
    if 'duration' in fields:
        shot['duration'] = _number(fields['duration'], .1, 120, 'duration')
        prod = proposed.get('production')
        if isinstance(prod, dict) and prod.get('enabled') is True:
            from ai_studio.core.production.routing import _timing
            _timing(proposed, shot, prod, shot.get('production', {}))
    if 'quality_seeds' in fields:
        from .quality import require_legacy_quality
        require_legacy_quality(proposed)
        values = fields['quality_seeds']
        storage.fail(isinstance(values, dict) and values and not (values.keys() - set(quality.STAGES)),
                     'quality_seeds 必须包含有效阶段')
        if 'anchor' in values:
            storage.fail(_anchor_bootstrap(proposed) == sid, '只有当前自动定妆镜头可修改 anchor 种子')
        previous = shot.get('quality_seeds', {})
        storage.fail(isinstance(previous, dict), '已有 quality_seeds 格式无效')
        shot['quality_seeds'] = {**previous, **{key: quality._valid_seed(v) for key, v in values.items()}}
    numbers = {key: value for key, value in fields.items() if key in ROUTE_NUMBERS}
    if numbers:
        _edit_numbers(root, proposed, shot, numbers)
    _validate(proposed, root)
    result = {}
    if quality.enabled(proposed):
        stages, storyboard = _affected_stages(project, proposed, shot_at(project, sid), shot)
        if stages or storyboard:
            store = quality.CandidateStore(root)
            with store.claim() as acquired:
                if not acquired:
                    raise ActionConflict('候选状态正在更新，请刷新工程后重试')
                result = write_project(root, project, proposed, raw, action['revision'],
                                       before_replace=lambda: store.clear_edits(stages, storyboard=storyboard))
            return {**result, 'shot_id': sid, 'invalidated': [
                {'stage': stage, 'shot_id': sid_} for stage, sid_ in sorted(stages)],
                    'storyboard_recheck': storyboard}
    result = write_project(root, project, proposed, raw, action['revision'])
    return {**result, 'shot_id': sid}


def edit_asset_task(root, project, raw, action):
    fields = action['fields']
    storage.fail(isinstance(fields, dict) and set(fields) == {'prompt'},
                 '素材任务仅允许修改作者提示词 prompt')
    tid = storage.ident(action['task_id'], 64, 'task_id')
    value = text_prompt(fields['prompt'], 'prompt').strip()
    before = plan_asset_dag(project)
    storage.fail(before['status'] == 'ready', '素材 DAG 尚未启用或无效')
    storage.fail(any(row['task_id'] == tid for row in before['tasks']), '当前 DAG 没有这项任务')
    proposed = deepcopy(project)
    options = proposed['production']['asset_tasks']
    matches = [row for row in options.get('requirements', []) if _digest(_identity(row)) == tid]
    storage.fail(len(matches) == 1, '此任务没有唯一的作者条目，请先在工程中明确素材需求')
    matches[0]['prompt'] = value
    after = plan_asset_dag(proposed)
    storage.fail(after['status'] == 'ready', '素材 DAG 无效：' + '；'.join(after['blocked_reasons']))
    prior = {row['task_id']: row['fingerprint'] for row in before['tasks']}
    invalidated = [row['task_id'] for row in after['tasks'] if row['fingerprint'] != prior[row['task_id']]]
    result = write_project(root, project, proposed, raw, action['revision'])
    return {**result, 'task_id': tid, 'invalidated_task_ids': invalidated}
