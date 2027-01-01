"""Approval and provenance boundary for the opt-in local visual pipeline."""
from __future__ import annotations

import json
import math
from pathlib import Path
import tempfile
import time
import uuid

from ai_studio.core.media.publication import publish_file
from .shot_pipeline.evidence import (
    Blocked, _ApprovedClient, _artifact, _attempt_dir, _bytes, _candidate_path, _file_sha,
    _id, _new, _path, _receipts, _sha, _shot_id,
)
from .shot_pipeline.planning import _context, _match, _select
from .shot_pipeline.review import _review


def plan_project(project_dir):
    return _context(project_dir, _reuse_asset_snapshot=True)[2]


def review_project(project_dir, pid, *, approve=False, decision_ref=None):
    root, _, plan = _context(project_dir)
    _match(plan, pid)
    if decision_ref is not None and not approve:
        raise Blocked("Agent 决策只用于明确批准")
    if decision_ref is None:
        return _review(root, plan, 'approve' if approve else 'review')
    return _review(root, plan, 'approve', decision_ref=decision_ref)


def render_shot(project_dir, sid, pid, *, client=None, new_take=False, acknowledge_unconfirmed=None, acknowledge_prior_job=None):
    from .routing import execute_route, LocalVisualClient
    from ai_studio.core.comfy.client import ComfyRuntimeDependencyError
    from . import durable
    from .shot_recovery import approved_context, lock_dir, same_effect_pending, inspect_job
    from ai_studio.core.asset_tasks.ledger import storage

    root, project, plan, record = approved_context(project_dir, sid, pid)
    route = record['route']
    def still_approved():
        approved_context(root, sid, pid)
    with storage.claim(root, lock_dir(sid), create=True) as acquired:
        if not acquired:
            raise Blocked('镜头正在渲染或恢复')
        still_approved()
        if str(sid) in plan.get("video_carry_forward", {}):
            raise Blocked("carried video must be explicitly adopted, not re-rendered")
        attempts = _receipts(root, pid, sid)
        outstanding = same_effect_pending(root,sid,pid,route['route_id'],attempts)
        if outstanding:
            item = next((r for r in outstanding if r['attempt_id']==(acknowledge_unconfirmed or acknowledge_prior_job)),
                        outstanding[0])
            manual = (new_take and item['status']=='unconfirmed'
                      and acknowledge_unconfirmed==item['attempt_id'] and acknowledge_prior_job is None)
            prior_job = (new_take and item['status']=='submitted' and item['plan_id']!=pid
                         and acknowledge_prior_job==item['attempt_id'] and acknowledge_unconfirmed is None)
            if not manual and not prior_job:
                return item
            prefix = (_attempt_dir(root, item['plan_id'], sid) / item['attempt_id']).relative_to(root).as_posix()
            initial = storage.document(root, prefix + '/started.json')
            evidence={}
            if prior_job:
                observation=inspect_job(root,sid,item['attempt_id'],item['plan_id'])
                if observation.get('remote_state') not in ('success','error'):
                    raise Blocked('旧作业尚无可信终态，不允许再次付费提交；先 inspect-job')
                note='prior-plan job terminal verified by GET; explicit new-take acknowledged'
                evidence={'acknowledged_job_id':observation['job_id'],'observed_remote_state':observation['remote_state']}
            else:
                note='explicit operator acknowledgement after manual queue/history inspection'
            durable.save_result(root,prefix,initial|{'status':'abandoned','note':note}|evidence,
                                guard=still_approved)
            remaining=[r for r in outstanding if r['attempt_id']!=item['attempt_id']]
            if remaining:
                return remaining[0]
        elif acknowledge_unconfirmed is not None or acknowledge_prior_job is not None:
            raise Blocked('不存在匹配的待处理尝试，不接受该 ID')
        if not new_take:
            previous = next((x for x in reversed(attempts) if x['status'] == 'rendered'), None)
            if previous:
                _artifact(root, previous['artifact'])
                return previous
            from .still_adoption import adopted_stills
            if sid in adopted_stills(root,plan,only_ids={sid}):
                raise Blocked('此镜已有明确采用的原首帧候选，请检查 QC 或选择首帧；不重复提交')
            terminal = next((x for x in reversed(attempts) if x['status'] == 'failed' and x.get('job_id')), None)
            if terminal:
                return terminal | {'next_step':'明确执行 new-take 才会新提交'}
        aid = uuid.uuid4().hex
        parent = _attempt_dir(root, pid, sid) / aid
        prefix = parent.relative_to(root).as_posix()
        receipt = {'schema_version': 1, 'plan_id': pid, 'shot_id': sid, 'attempt_id': aid,
                   'route_id': route['route_id'], 'started_ns': time.time_ns(), 'status': 'pending',
                   'submission_protocol':1}
        storage.publish(root, prefix+'/started.json', _bytes(receipt), guard=still_approved)
        start = dict(receipt)
        t0 = time.monotonic()
        guarded=None
        try:
            audio_guided = route.get('render_mode') == 'pika-dialogue-take'
            if audio_guided:
                from . import director_take
                output = director_take.OUTPUT
            else:
                output = project['production']['workflows'][route['workflow_id']]['output']
            guarded = durable.DispatchClient(LocalVisualClient() if client is None else client,
                                             root, prefix, start, output, still_approved)
            result = (director_take.render_take(root, record, pid, guarded, still_approved) if audio_guided else
                      execute_route(project, record['shot'], root, record['assets'],
                                    client=guarded, expected_route_id=route['route_id']))
            receipt['status'] = result.get('status')
            if receipt['status'] not in ('rendered', 'failed', 'blocked'):
                raise ValueError('渲染器返回了未知状态')
            if receipt['status'] == 'rendered':
                still_approved()
                if result.get('route_id') != route['route_id']:
                    raise Blocked('返回的路由与审核路由不符')
                artifact = {k: result[k] for k in ('path', 'sha256')}
                artifact['kind'] = result.get('media_type', result.get('kind'))
                if artifact['kind'] != route['media_type']:
                    raise Blocked('产物类型与审核计划不符')
                _candidate_path(root, sid, result.get('render_id'), artifact)
                _artifact(root, artifact)
                receipt['artifact'] = artifact
            for key in ('workflow_id', 'render_id', 'prompt_id', 'job_id', 'gpu_seconds', 'actual_cost', 'currency',
                        'blocked_reasons', 'reason', 'error', 'runtime_preflight'):
                if key in result:
                    receipt[key] = result[key]
        except ComfyRuntimeDependencyError as exc:
            receipt.update(status='blocked', error=str(exc), runtime_preflight=exc.code)
        except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
            receipt.update(status='failed', error=str(exc))
        receipt['wall_seconds'] = round(time.monotonic() - t0, 6)
        if receipt['status'] != 'rendered' and not (guarded and guarded.terminal_error):
            pending = durable.unresolved(root, prefix, start)
            if pending['status'] in ('submitted', 'unconfirmed'):
                return pending | {'note':str(receipt.get('error') or receipt.get('blocked_reasons'))[:4096]}
        if guarded and guarded.terminal_error and receipt['status']!='rendered':
            _,accepted=durable.read_dispatch(root,prefix,start)
            receipt.update(status='failed',job_id=accepted['job_id'],prompt_id=accepted['job_id'])
        durable.save_result(root, prefix, receipt, guard=still_approved if receipt['status']=='rendered' else None)
        return receipt


def _known_total(receipts, key):
    vals = [r.get(key) for r in receipts]
    if vals and all(type(v) in (int,float) and math.isfinite(v) and v >= 0 for v in vals):
        return sum(vals)
    return None


def _inspect(root, project, row, attempts, candidate, image_contract=None):
    from .qc import inspect_shot
    metrics = {'attempts': len(attempts)}
    for key in ('wall_seconds', 'gpu_seconds', 'actual_cost'):
        total = _known_total(attempts, key)
        if total is not None:
            metrics[key] = total
    currencies = {r.get('currency') for r in attempts}
    if len(currencies) == 1 and None not in currencies:
        metrics['currency'] = currencies.pop()
    else:
        metrics.pop('actual_cost', None)
    entry = [{**candidate['artifact'], **metrics}] if candidate else []
    route = row['route']
    if (route.get('render_mode') in ('h3-director-i2v', 'h3-director-fl2va', 'pika-dialogue-take')
            and (candidate or {}).get('layer', {}).get('kind') != 'editorial-replacement'):
        timing = route['timing']
        # This raw visual candidate uses H3's 17k+5 render length, not
        # the approved delivery cut. Composition trims it without retiming.
        route = {**route, 'timing': {**timing, 'duration': route['render_frames'] / timing['fps']}}
    result = inspect_shot(project, row['shot'], root, entry, route=route, image_contract=image_contract)
    # Attempts without an artifact (e.g. all submissions blocked) still consumed
    # wall time. Keep that observation in the same summary as other shots.
    if not candidate:
        result['metrics']['actual'].update({key: metrics.get(key) for key in ('attempts','wall_seconds','gpu_seconds')})
        if 'actual_cost' in metrics:
            result['metrics']['actual']['cost_by_currency'] = {metrics['currency']: metrics['actual_cost']}
    result['attempt_metrics'] = metrics
    result['attempt_id'] = candidate['attempt_id'] if candidate else None
    return result


def _finished(root, pid):
    folder = _path(root, f'output/production/finishes/{pid}')
    latest = {}
    if not folder.exists():
        return latest
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or path.suffix != '.json':
            raise Blocked('无效收尾记录')
        data = json.loads(path.read_text(encoding='utf-8'))
        if _sha(_bytes(data)) != path.stem or data['plan_id'] != pid:
            raise Blocked('收尾记录完整性校验失败')
        shot = data['shot_id']
        if shot not in latest or latest[shot]['finished_ns'] < data['finished_ns']:
            latest[shot] = data
    return latest


def inspect_project(project_dir, sid=None, *, report=False, aid=None, finished_seconds=None):
    from .qc import summarize_qc

    contracts = {}
    root, project, plan = _context(project_dir, _image_contracts=contracts)
    if finished_seconds is not None and (not report or type(finished_seconds) not in (float, int)
                                          or not math.isfinite(finished_seconds) or finished_seconds <= 0):
        raise Blocked('成片时长必须是已确认的有限正数')
    if aid is not None:
        _id(aid, 32, 'attempt_id')
        if sid is None:
            raise Blocked('检查指定候选必须同时提供镜号 --shot')
    rows = plan['shots'] if sid is None else [_select(plan, sid)]
    from .video_adoption import adopted_candidates
    adopted=adopted_candidates(root,project,plan,only_ids={row['shot_id'] for row in rows})
    results, counts, all_attempts = [], {}, []
    for row in rows:
        attempts = _receipts(root, plan['plan_id'], row['shot_id'])
        for a in attempts:
            counts[a['status']] = counts.get(a['status'], 0) + 1
        all_attempts.extend(attempts)
        imported=adopted.get(row['shot_id'])
        if str(row['shot_id']) in plan.get('video_carry_forward',{}) and (imported is None or attempts):
            if aid is not None or attempts:
                raise Blocked('carried video requires its original adoption before inspection')
        candidates=([imported] if imported is not None else [])+attempts
        derived = []
        if project['production'].get('kind') == 'comic' and plan.get('director_phase') == 'video' and imported is None:
            from .layer_candidates import current_layer, for_shot, get
            if aid is not None:
                if not any(a['attempt_id'] == aid for a in attempts):
                    chosen = get(root, plan, row, attempts, aid)
                    if chosen is not None:
                        derived = [chosen]
            else:
                invalid = []
                valid = for_shot(root, plan, row, attempts, invalid=invalid)
                preferred = current_layer(attempts, valid, invalid)
                derived = [preferred] if preferred is not None else []
        latest = next((x for x in reversed(candidates+derived) if x['status'] == 'rendered'
                       and (aid is None or x['attempt_id'] == aid)), None)
        if aid is not None and latest is None:
            raise Blocked('指定候选未成功渲染或不在当前计划中')
        result=_inspect(root, project, row, candidates, latest, contracts.get(row["shot_id"]))
        if latest is not None and 'adoption' in latest:
            result['adoption']=latest['adoption']
        if latest is not None and 'layer' in latest:
            result['layer'] = latest['layer']
        results.append(result)
    out = {'scope': ('current-plan-with-explicit-video-adoptions' if plan.get('director_phase')=='video' else 'current-plan-with-explicit-still-adoptions') if adopted else 'current-plan-only',
           'plan_id': plan['plan_id'], 'results': results, 'attempt_counts': counts}
    if adopted:
        out['adopted_count']=len(adopted)
    if not report:
        states = {r['status'] for r in results}
        out['status'] = next((state for state in ('blocked', 'failed', 'needs_review') if state in states), 'pass')
    if report:
        if 'camera_sequence_review' in plan:
            review = plan['camera_sequence_review']
            out['camera_sequence_review'] = dict(review,
                findings=[f for f in review['findings'] if sid is None or sid in f['shot_ids']],
                geometry=[g for g in review['geometry'] if sid is None or sid == g['shot_id']])
        if 'continuity_review' in plan:
            review = plan['continuity_review']
            out['continuity_review'] = dict(review,
                findings=[f for f in review['findings'] if sid is None or f['shot_id'] == sid],
                shots=[r for r in review['shots'] if sid is None or r['shot_id'] == sid])
        if 'dialogue_review' in plan:
            review = plan['dialogue_review']
            out['dialogue_review'] = dict(review, shots=[r for r in review['shots'] if sid is None or r['shot_id']==sid])
        if 'asset_task_review' in plan:
            out['asset_task_review'] = plan['asset_task_review']
        if 'production_flow' in plan: out['production_flow'] = plan['production_flow']
        out['summary'] = summarize_qc(results, finished_seconds=finished_seconds)
        out['summary']['finished_seconds_basis'] = 'user-supplied actual final runtime' if finished_seconds else None
        exported = _finished(root, plan['plan_id'])
        verified = []
        for row in rows:
            entry = exported.get(row['shot_id'])
            if entry:
                _artifact(root, entry['result'])
                verified.append(entry)
        out['final_review'] = {'exported_shots': len(verified),
                               'exported_shot_rate': len(verified)/len(rows),
                               'human_reviewed_shots': sum(e['human_review_acknowledged'] for e in verified),
                               'retried_shots': sum(r['attempt_metrics']['attempts'] > 1 for r in results),
                               'receipts': verified}
        # Includes blocked/failed/interrupted attempts even if a shot has no candidate.
        from .shot_recovery import same_effect_pending
        unresolved=[]
        for row in rows:
            current_attempts=[a for a in all_attempts if a['shot_id']==row['shot_id']]
            unresolved.extend(same_effect_pending(root,row['shot_id'],plan['plan_id'],row['route'].get('route_id'),current_attempts))
            unresolved.extend(a for a in current_attempts if a['status']=='interrupted_before_dispatch')
        out['unresolved_attempts'] = [{k:a[k] for k in ('shot_id','plan_id','attempt_id','status','job_id','next_step') if k in a}
                                      for a in unresolved]
        out['observed_attempts'] = {'total': len(all_attempts), 'wall_seconds': _known_total(all_attempts,'wall_seconds'),
                                    'gpu_seconds': _known_total(all_attempts,'gpu_seconds')}
    return out


def plan_repair(project_dir, sid, aid, defect, *, target_workflow=None, repair_assets=None, max_attempts=3):
    """Advisory only: authenticate the exact candidate in the current approved plan."""
    from .repair import plan_shot_repair

    _id(aid, 32, 'attempt_id')
    root, project, plan = _context(project_dir)
    row = _select(plan, sid)
    _match(plan, plan['plan_id'])
    _review(root, plan, 'check')
    attempts = _receipts(root, plan['plan_id'], sid)
    candidate = next((a for a in attempts if a['attempt_id'] == aid and a['status'] == 'rendered'), None)
    if candidate is None or candidate['route_id'] != row['route']['route_id']:
        raise Blocked('指定候选未成功渲染或不属于当前审批路线')
    _artifact(root, candidate['artifact'])
    return plan_shot_repair(project, row['shot'], root, row['route'], candidate, defect,
                            target_workflow=target_workflow, attempts=len(attempts),
                            repair_assets=repair_assets, max_attempts=max_attempts, plan_id=plan['plan_id'])


def finish_candidate(project_dir, sid, aid, destination, *, accept_review=False, **options):
    from .finish import finish_visual
    from .qc import inspect_shot

    _id(aid, 32, 'attempt_id')
    contracts = {}
    root, project, plan = _context(project_dir, _image_contracts=contracts)
    row = _select(plan, sid)
    _match(plan, plan['plan_id'])
    _review(root, plan, 'check')
    attempts = _receipts(root, plan['plan_id'], sid)
    candidate = next((x for x in attempts if x['attempt_id'] == aid and x['status'] == 'rendered'), None)
    if not candidate:
        raise Blocked('指定候选不在当前计划中或未成功渲染')
    source = candidate['artifact']
    _artifact(root, source)
    result = _inspect(root, project, row, attempts, candidate, contracts.get(sid))
    if result['status'] not in ('pass','needs_review') or (result['status'] == 'needs_review' and not accept_review):
        raise Blocked('候选未通过技术质检或尚未明确人工复核；请先查看 qc')
    dst = _path(root, destination)
    internal_dirs = ('output/production', 'output/review')
    if any(dst.is_relative_to(root / folder) for folder in internal_dirs):
        raise Blocked('交付文件不能写入不可变的内部审核或候选目录')
    history = _path(root, f'output/production/finishes/{plan["plan_id"]}')
    if history.exists() and not history.is_dir():
        raise Blocked('收尾记录目录无效')
    if dst.exists() or dst.is_symlink():
        raise Blocked('收尾目标已存在，不会覆盖')
    staging_parent = dst.parent
    while not staging_parent.exists():
        staging_parent = staging_parent.parent
    with tempfile.TemporaryDirectory(prefix='.production-finish-', dir=staging_parent) as tmp:
        temp_output = Path(tmp) / ('delivery' + dst.suffix.lower())
        finished = finish_visual(root, source['path'], temp_output.relative_to(root).as_posix(), **options)
        delivery_contract = None
        if source['kind'] == 'image':
            measured = result['artifacts'][0]
            delivery_contract = {'canvas': tuple(options.get(k) if options.get(k) is not None else measured[k]
                                                  for k in ('width', 'height'))}
        delivery_qc = inspect_shot(project, row['shot'], root, [finished], route=row['route'],
                                  image_contract=delivery_contract)
        objective = delivery_qc['metrics']['objective_status']
        if objective != 'pass' or delivery_qc['status'] in ('blocked', 'failed'):
            failures = [x['message'] for x in delivery_qc['checks']
                        if x['status'] in ('blocked', 'failed') or x.get('code') == 'sampling']
            raise Blocked('导出后的实际文件未通过技术质检，未发布：' + '；'.join(failures))
        dst.parent.mkdir(parents=True, exist_ok=True)
        _path(root, destination)
        def guard():
            # Check the reviewed source and final bytes again before promoting the staged file.
            _artifact(root, source)
            _artifact(root, finished)
            _, current_project, current = _context(root)
            _match(current, plan['plan_id'])
            _review(root, current, 'check')
            if row['route']['media_type'] == 'video' and not row['route'].get('director_source'):
                from ai_studio.core.review.quality import ensure_storyboard_review
                ensure_storyboard_review(current_project, root)
            _path(root, destination)
        publish_file(temp_output, dst, finished['sha256'], guard=guard)
        finished['path'] = dst.relative_to(root).as_posix()
    event = {'status': 'finished', 'delivery_objective_status': objective, 'attempt_id': aid, 'plan_id': plan['plan_id'], 'shot_id': sid,
             'finished_ns': time.time_ns(), 'human_review_acknowledged': accept_review, 'result': finished}
    sealed = _bytes(event)
    _new(_path(root, f'output/production/finishes/{plan["plan_id"]}/{_sha(sealed)}.json'), sealed)
    return event
