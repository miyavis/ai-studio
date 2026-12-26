"""Current immutable receipts and an actionable, read-only production checklist."""
from __future__ import annotations

from collections import Counter
from itertools import islice

from .intent import flow_intent
from ..gate import asset_status, load_project, reference_matches
from ..ledger import storage

_MAX_ACTIONS=12
_MAX_ASSET_PREFLIGHTS=3
_MAX_SHOT_INSPECTIONS=96
_MAX_SHOT_ATTEMPTS=32
_INPUT_ERRORS=(ValueError,OSError,RuntimeError,KeyError,TypeError,OverflowError)


def _action(root,stage,action,*args, module=None, **details):
    item={'stage':stage,'action':action,**details}
    if module: item['argv']=['python','-m',module,str(root),*(str(x) for x in args)]
    return item


def _frozen_review(root, task, receipt, *, decision=None):
    """Read the same immutable evidence required by the eventual explicit command."""
    from ..ledger.approval import (_approved, _manifest, _paths, _promotion, _snapshot,
                                   _validate_legacy_canvas)
    from ..ledger.lifecycle import checkpoint, task_record

    aid = receipt['attempt_id']
    pins = task['dependency_pins']
    approval_id = storage.sha(storage.encoded(_snapshot(receipt)))
    frozen_task = task_record(task)
    paths = _paths(frozen_task, approval_id)
    expected = paths[:len(paths) if decision == 'promoted' else 3 if decision else 2]
    present = [p for p in expected if storage.checked(root, p).exists()]
    if not present and decision is None:
        return None
    if decision is not None:
        storage.fail(present == list(expected), '素材审核、批准或晋升记录缺失；请检查收据')
    versions = checkpoint(root, present, None)
    _validate_legacy_canvas(root, task, frozen_task, aid, pins)
    manifest, page, _, guard = _manifest(root, frozen_task, aid, pins, approval_id)
    if paths[0] in present:
        storage.fail(storage.document(root, paths[0]) == manifest, '素材审核清单已改变')
    if paths[1] in present:
        storage.fail(storage.bounded(root, paths[1], len(page)) == page, '素材审核页已改变')
    if decision:
        _approved(root, manifest, paths)
    if decision == 'promoted':
        storage.fail(storage.document(root, paths[3]) == _promotion(frozen_task, manifest), '素材晋升记录已改变')
    guard()
    versions()
    if len(present) < 2:
        return None  # Interrupted review: the exact same command may finish it.
    return {'approval_id': approval_id, 'review_path': paths[1]}


def _registration_conflict(project, task):
    from ..ledger.lifecycle import COLLECTIONS

    library = project.get('visual_assets') or {}
    cards = library.get(COLLECTIONS[task['kind']], {})
    card = cards.get(task['asset_id'])
    if card is None:
        return False
    refs = card['references']
    return any(reference_matches(card, {'path': ref} if isinstance(ref, str) else ref, task)
               for ref in refs)


def _asset_next(root,project,task,budget):
    tid=task['task_id']; module='ai_studio.cli.asset_tasks'
    def task_action(action,*args,**details):
        return _action(root,'assets',action,*args,task_id=tid,module=module if args else None,**details)
    if task['status']=='approved': return None
    if task.get('history_error'):
        return task_action('inspect_ledger',reason=task['history_error'])
    if task['status']=='blocked':
        return task_action('resolve_requirements',reason='; '.join(task['reasons']))
    history=task.get('history') or {}
    current=[r for r in (history.get('attempts') or []) if r.get('dependency_pins')==task['dependency_pins']]
    if history.get('status')=='rendering': return task_action('wait_for_attempt')
    advisory=history.get('next_step') or {}
    if advisory.get('action')=='manual_check':
        return task_action('inspect_submission',reason=advisory['note'])
    if current:
        latest=current[-1]
        if latest['status']=='submitted':
            return task_action('recover_attempt','recover',tid,latest['attempt_id'],latest['render_plan_id'],
                               note='只通过已有任务 ID 查询与恢复，不重新提交 GPU 作业。')
        if latest['status']=='unconfirmed':
            return task_action('inspect_submission',reason='服务是否已接受请求未确认；先检查 ComfyUI 队列及历史，不重发。')
    candidates=[r for r in current if r.get('status')=='candidate']
    approvals=history.get('approvals',[])
    try:
        if approvals:
            latest=approvals[-1]
            receipt=next(r for r in candidates if r['attempt_id']==latest['attempt_id'])
            evidence=_frozen_review(root,task,receipt,decision='promoted' if latest['promoted'] else 'approved')
            args=('promote',tid,latest['attempt_id'],evidence['approval_id'])
            if latest['promoted']:
                if _registration_conflict(project,task):
                    return task_action('resolve_registration_conflict',
                                       reason='已有匹配的已批准参考；请人工处理，不建议直接覆盖。',**evidence)
                return task_action('apply_promotion',*args,'--apply',**evidence,
                                   note='人工确认已预览的登记条目后再应用；状态命令不会写注册表。')
            return task_action('promote',*args,**evidence,
                               note='先查看拟登记条目；本命令不写注册表。')
        if candidates:
            latest=candidates[-1]
            evidence=_frozen_review(root,task,latest)
            if evidence:
                return task_action('explicit_approve','approve',tid,latest['attempt_id'],evidence['approval_id'],
                                   **evidence,note='人工打开审核页核对后才执行。')
            return task_action('review_candidate','review',tid,latest['attempt_id'])
    except _INPUT_ERRORS + (StopIteration,) as exc:
        return task_action('inspect_ledger',reason=str(exc) or '当前候选与审批历史不一致')
    if any(r['status']=='pending' and 'render_plan_id' not in r for r in current):
        return task_action('inspect_submission',reason='旧版中断的尝试缺少已验证作业绑定；先检查 ComfyUI 队列、历史及输出，不重发。')
    if history.get('attempt_count',0)>=budget:
        return task_action('budget_exhausted',reason='已用尽当前素材指纹的尝试预算，请先检查历史与意图。')
    if task.get('prompt') and task.get('workflow'):
        return task_action('render_plan','render-plan',tid)
    return task_action('define_or_import',reason='明确提示词和已登记静帧流程，或登记现有已批准的本地素材。')


def _assets(root, project, report):
    # report is generated by this flow's fresh read, never an execution grant.
    if report.get('status')!='ready':
        return {'status':'blocked','counts':{},'blocked_reasons':report.get('blocked_reasons',[]),
                'metrics':{},'tasks':[]},[_action(root,'assets','fix_asset_dag')]
    rows=report['tasks']; budget=report['max_attempts']; counts=Counter(t['status'] for t in rows)
    cards=[]; actions=[]; first_wins=known_first=observed_attempts=observed_retries=measured_tasks=0
    for task in rows:
        history=task.get('history') or {}; attempts=history.get('attempts',[])
        if 'attempt_count' in history:
            measured_tasks+=1; observed_attempts+=history['attempt_count']
            observed_retries+=max(0,history['attempt_count']-1)
        reference=task.get('reference')
        if reference and attempts:
            approved=next((a for a in history.get('approvals',[]) if a.get('promoted')
                  and all(a['candidate'].get(k)==reference[k] for k in ('path','sha256'))),None)
            if approved:
                known_first+=1; first_wins+=approved['attempt_id']==attempts[0]['attempt_id']
        card={k:task[k] for k in ('task_id','fingerprint','kind','asset_id','variant','status','reference',
                                  'required_by','affected_shots','dependencies','reasons','dependency_pins')}
        card['attempt_count']=history.get('attempt_count'); card['ledger_status']=history.get('status')
        if 'history_error' in task: card['history_error']=task['history_error']
        cards.append(card)
        action=_asset_next(root,project,task,budget)
        if action: actions.append(action)
    metrics={'attempts_observed':observed_attempts if measured_tasks else None,
             'retries_observed':observed_retries if measured_tasks else None,'tasks_with_attempt_evidence':measured_tasks,
             'first_round_approved':first_wins if known_first else None,'first_round_evidence_count':known_first,
             'first_round_approval_rate':round(first_wins/known_first,6) if known_first else None,
             'shared_approved_assets':sum(t['status']=='approved' and len(t['required_by'])>1 for t in rows),
             'reuse_basis':'approved registry references with multiple authored direct uses; not rendered usage',
             'actual_cost':None}
    from ..render import plan_asset_render
    preflights=0
    for action in actions[:_MAX_ACTIONS]:
        if action['action']!='render_plan' or preflights>=_MAX_ASSET_PREFLIGHTS: continue
        preflights+=1
        checked=plan_asset_render(root,action['task_id'])
        if checked['status']=='ready':
            action.update(render_plan_id=checked['render_plan_id'],workflow_id=checked['route']['workflow_id'])
        else:
            action.update(action='render_plan_blocked',blocked_reasons=checked['blocked_reasons'])
    return {'status':'ready' if report['all_approved'] else 'needs_review','counts':dict(counts),
            'max_attempts':budget,'metrics':metrics,'tasks':cards,'actions_omitted':max(0,len(actions)-_MAX_ACTIONS)},actions[:_MAX_ACTIONS]


def _visual(root, raw, intent, assets, *, records_only=False):
    from ai_studio.core.production import pipeline

    visual={'status':'blocked','plan_id':None,'approval_status':'unchecked','candidate_count':0,'shots':[],
            'blocked_reasons':intent['blocked_reasons'] or assets.get('blocked_reasons',[]),'shots_inspected':0}
    if not intent['formal_ready'] or assets['status']=='blocked': return visual,[]
    module='ai_studio.cli.production'
    try:
        production=pipeline.plan_project(root)
        if production['project_sha256']!=storage.sha(raw):
            raise ValueError('项目在编排读取期间已更改；重新运行 flow')
        pid=production['plan_id']; visual.update(plan_id=pid,blocked_reasons=[])
        rows=production['shots']
        visual['shots']=[{'shot_id':r['shot_id'],'status':r['status'],'blocked_reasons':r['blocked_reasons'],
                          'media_type':r['route'].get('media_type'),
                          'director_source_bound':bool(r['route'].get('director_source'))} for r in rows]
        # The current planner binds the approved still selection and actual
        # source bytes before exposing director_stills.
        selected=production.get('director_storyboard')
        sources=[r['route'].get('director_source') for r in rows]
        if (production.get('director_phase')=='video' and selected and rows
                and all(isinstance(src,dict) and src.get('frames_id')==selected['frames_id']
                        and src.get('still_plan_id')==selected['still_plan_id']
                        and src.get('role')=='storyboard_frame' and isinstance(src.get('sha256'),str)
                        and len(src['sha256'])==64 for src in sources)):
            visual['director_stills']={**selected,'verified':True,'selected_count':len(rows),
                                       'shot_ids':[r['shot_id'] for r in rows]}
        if production['status']!='ready':
            visual['blocked_reasons']=['当前正式视觉计划未就绪；查看逐镜的真实路由与素材缺项。']
            return visual,[_action(root,'visual','inspect_plan','plan',module=module)]
        try:
            review_path=pipeline._review(root,production,'check')['path']
            visual.update(approval_status='approved',review_path=review_path)
        except pipeline.Blocked as exc:
            valid_review_without_approval=str(exc)=='尚未明确批准本计划'
            visual.update(status='needs_review',approval_status='awaiting_approval' if valid_review_without_approval
                          else 'review_required',blocked_reasons=[str(exc)])
            if valid_review_without_approval:
                return visual,[_action(root,'visual','explicit_approve','approve',pid,module=module,
                                       note='人工打开审核页核对后才执行。')]
            return visual,[_action(root,'visual','review_plan','review',pid,module=module)]
        if records_only and production.get('director_phase') == 'video':
            # The viewer joins recorded adoptions to its own bounded receipt
            # inventory. Production adoption deliberately runs objective QC.
            visual.update(status='needs_review', candidate_source='recorded')
            return visual,[]
        from ai_studio.core.production.video_adoption import adopted_candidates
        import json
        adopted=adopted_candidates(root,json.loads(raw.decode("utf-8-sig")),production)
        actions=[]
        for row,shot in zip(rows,visual['shots']):
            if visual['shots_inspected']>=_MAX_SHOT_INSPECTIONS: break
            sid=row['shot_id']; visual['shots_inspected']+=1
            try:
                attempt_dir=pipeline._attempt_dir(root,pid,sid)
                if attempt_dir.is_dir() and len(list(islice(attempt_dir.iterdir(),_MAX_SHOT_ATTEMPTS+1)))>_MAX_SHOT_ATTEMPTS:
                    raise ValueError('尝试历史超过看板上限；使用正式报告检查。')
                attempts=pipeline._receipts(root,pid,sid)
                original=adopted.get(sid)
                latest=next((r for r in reversed(attempts) if r['status']=='rendered'),original)
                shot['attempt_count']=len(attempts)
                if latest is None:
                    if attempts and attempts[-1]['status']=='pending':
                        shot['candidate_status']='pending_or_interrupted'
                        actions.append(_action(root,'visual','check_existing_attempt','report','--shot',sid,module=module,shot_id=sid))
                    else:
                        shot['candidate_status']='missing'
                        if str(sid) in production.get('video_carry_forward',{}):
                            shot['candidate_status']='adoption_required'
                            if not any(a.get('action')=='adopt_original_videos' for a in actions):
                                actions.append(_action(root,'visual','adopt_original_videos','adopt-videos',pid,'--selection',
                                    json.dumps(production['video_carry_forward'],sort_keys=True),module=module))
                            continue
                        actions.append(_action(root,'visual','render_approved_shot','render',sid,pid,module=module,shot_id=sid))
                    continue
                if latest['route_id']!=row['route']['route_id'] or latest['artifact']['kind']!=row['route']['media_type']:
                    raise ValueError('候选收据与当前镜头路线不匹配')
                artifact=latest['artifact']; before=storage.version(root,artifact['path'])
                pipeline._artifact(root,artifact)
                if storage.version(root,artifact['path'])!=before:
                    raise ValueError('候选在检查期间改变')
                shot.update(candidate_status='needs_human_qc',candidate=artifact,attempt_id=latest['attempt_id'])
                if 'adoption' in latest:
                    shot['adoption']=latest['adoption']
                visual['candidate_count']+=1
                actions.append(_action(root,'visual','qc_candidate','qc','--shot',sid,'--attempt',latest['attempt_id'],
                                       module=module,shot_id=sid))
            except _INPUT_ERRORS as exc:
                shot.update(candidate_status='invalid_or_unchecked',candidate_reason=str(exc))
                actions.append(_action(root,'visual','inspect_candidate_history',shot_id=sid,reason=str(exc)))
        visual.update(status='needs_review',shots_deferred=len(rows)-visual['shots_inspected'],
                      actions_omitted=max(0,len(actions)-_MAX_ACTIONS))
        return visual,actions[:_MAX_ACTIONS]
    except _INPUT_ERRORS as exc:
        visual['blocked_reasons']=[str(exc)]
        return visual,[_action(root,'visual','inspect_plan','plan',module=module)]


def plan_flow(project_dir):
    """Production checklist, including current adoption checks."""
    return _flow(project_dir, records_only=False)


def observe_flow(project_dir, *, observe_assets):
    """Plan from current inputs, but read existing video QC without rerunning it."""
    return _flow(project_dir, records_only=True, _observe_assets=observe_assets)


def _flow(project_dir, *, records_only, _observe_assets=None):
    try:
        root,project,raw=load_project(project_dir)
        intent=flow_intent(project,root)
        if intent is None: return {'schema_version':1,'status':'disabled','blocked_reasons':['未启用 production.flow']}
        report=asset_status(project,root,include_ledger=True)
        assets,asset_actions=_assets(root,project,report)
        visual,visual_actions=_visual(root,raw,intent,assets,records_only=records_only)
        _,_,end=load_project(root)
        if raw!=end: raise ValueError('项目在流程检查期间改变；重新运行 flow')
        if _observe_assets is not None:
            _observe_assets(storage.sha(raw),report)
        editorial=[] if intent['formal_ready'] else [_action(root,'editorial','resolve_flow_intent',
                                                              reasons=intent['blocked_reasons'])]
        return {'schema_version':1,'mode':intent['mode'],'status':visual['status'],'read_only':True,'intent':intent,
                'assets':assets,'visual':visual,'next_actions':editorial+asset_actions+visual_actions,
                'delivery_note':'本看板不会合成或生成音频；成片仍须人工检查并仅使用已授权现有素材。'}
    except _INPUT_ERRORS as exc:
        return {'schema_version':1,'status':'blocked','blocked_reasons':[str(exc)],'read_only':True}
