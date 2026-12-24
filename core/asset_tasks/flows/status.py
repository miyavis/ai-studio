"""Current immutable receipts and an actionable, read-only production checklist."""
from __future__ import annotations

from collections import Counter
from itertools import islice

from .intent import flow_intent
from ..gate import asset_status, load_project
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


def _asset_next(root,task,budget):
    tid=task['task_id']; module='cli.asset_tasks'
    def task_action(action,*args,**details):
        return _action(root,'assets',action,*args,task_id=tid,module=module if args else None,**details)
    if task['status']=='approved': return None
    if task.get('history_error'):
        return task_action('inspect_ledger',reason=task['history_error'])
    if task['status']=='blocked':
        return task_action('resolve_requirements',reason='; '.join(task['reasons']))
    history=task.get('history') or {}
    approvals=history.get('approvals',[])
    if approvals:
        latest=approvals[-1]
        return task_action('promote','promote',tid,latest['attempt_id'],latest['approval_id'],
                           note='先查看登记条目，确认后再显式 --apply；状态命令不会写注册表。')
    if history.get('status')=='rendering': return task_action('wait_for_attempt')
    current=[r for r in (history.get('attempts') or [])
             if r.get('dependency_pins')==task['dependency_pins'] and r.get('status')=='candidate']
    if current:
        return task_action('review_candidate','review',tid,current[-1]['attempt_id'])
    if history.get('attempt_count',0)>=budget:
        return task_action('budget_exhausted',reason='已用尽当前素材指纹的尝试预算，请先检查历史与意图。')
    if task.get('prompt') and task.get('workflow'):
        return task_action('render_plan','render-plan',tid)
    return task_action('define_or_import',reason='明确提示词和已登记静帧流程，或登记现有已批准的本地素材。')


def _assets(root, project):
    report=asset_status(project,root,include_ledger=True)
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
        action=_asset_next(root,task,budget)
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


def _visual(root, raw, intent, assets):
    from core.production import pipeline

    visual={'status':'blocked','plan_id':None,'approval_status':'unchecked','candidate_count':0,'shots':[],
            'blocked_reasons':intent['blocked_reasons'] or assets.get('blocked_reasons',[]),'shots_inspected':0}
    if not intent['formal_ready'] or assets['status']=='blocked': return visual,[]
    module='cli.production'
    try:
        production=pipeline.plan_project(root)
        if production['project_sha256']!=storage.sha(raw):
            raise ValueError('项目在编排读取期间已更改；重新运行 flow')
        pid=production['plan_id']; visual.update(plan_id=pid,blocked_reasons=[])
        rows=production['shots']
        visual['shots']=[{'shot_id':r['shot_id'],'status':r['status'],'blocked_reasons':r['blocked_reasons'],
                          'media_type':r['route'].get('media_type')} for r in rows]
        if production['status']!='ready':
            visual['blocked_reasons']=['当前正式视觉计划未就绪；查看逐镜的真实路由与素材缺项。']
            return visual,[_action(root,'visual','inspect_plan','plan',module=module)]
        try:
            review=pipeline._review(root,production,'check')
            visual.update(approval_status='approved',review_path=review['path'])
        except pipeline.Blocked as exc:
            valid_review_without_approval=str(exc)=='尚未明确批准本计划'
            visual.update(status='needs_review',approval_status='awaiting_approval' if valid_review_without_approval
                          else 'review_required',blocked_reasons=[str(exc)])
            if valid_review_without_approval:
                return visual,[_action(root,'visual','explicit_approve','approve',pid,module=module,
                                       note='人工打开审核页核对后才执行。')]
            return visual,[_action(root,'visual','review_plan','review',pid,module=module)]
        actions=[]
        for row,shot in zip(rows,visual['shots']):
            if visual['shots_inspected']>=_MAX_SHOT_INSPECTIONS: break
            sid=row['shot_id']; visual['shots_inspected']+=1
            try:
                attempt_dir=pipeline._attempt_dir(root,pid,sid)
                if attempt_dir.is_dir() and len(list(islice(attempt_dir.iterdir(),_MAX_SHOT_ATTEMPTS+1)))>_MAX_SHOT_ATTEMPTS:
                    raise ValueError('尝试历史超过看板上限；使用正式报告检查。')
                attempts=pipeline._receipts(root,pid,sid)
                latest=next((r for r in reversed(attempts) if r['status']=='rendered'),None)
                shot['attempt_count']=len(attempts)
                if latest is None:
                    if attempts and attempts[-1]['status']=='pending':
                        shot['candidate_status']='pending_or_interrupted'
                        actions.append(_action(root,'visual','check_existing_attempt','report','--shot',sid,module=module,shot_id=sid))
                    else:
                        shot['candidate_status']='missing'
                        actions.append(_action(root,'visual','render_approved_shot','render',sid,pid,module=module,shot_id=sid))
                    continue
                if latest['route_id']!=row['route']['route_id'] or latest['artifact']['kind']!=row['route']['media_type']:
                    raise ValueError('候选收据与当前镜头路线不匹配')
                artifact=latest['artifact']; before=storage.version(root,artifact['path'])
                pipeline._artifact(root,artifact)
                if storage.version(root,artifact['path'])!=before:
                    raise ValueError('候选在检查期间改变')
                shot.update(candidate_status='needs_human_qc',candidate=artifact,attempt_id=latest['attempt_id'])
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
    """Read only. Outputs suggested commands, never runs review/approve/render/promote."""
    try:
        root,project,raw=load_project(project_dir)
        intent=flow_intent(project,root)
        if intent is None: return {'schema_version':1,'status':'disabled','blocked_reasons':['未启用 production.flow']}
        assets,asset_actions=_assets(root,project)
        visual,visual_actions=_visual(root,raw,intent,assets)
        _,_,end=load_project(root)
        if raw!=end: raise ValueError('项目在流程检查期间改变；重新运行 flow')
        editorial=[] if intent['formal_ready'] else [_action(root,'editorial','resolve_flow_intent',
                                                              reasons=intent['blocked_reasons'])]
        return {'schema_version':1,'mode':intent['mode'],'status':visual['status'],'read_only':True,'intent':intent,
                'assets':assets,'visual':visual,'next_actions':editorial+asset_actions+visual_actions,
                'delivery_note':'本看板不会合成或生成音频；成片仍须人工检查并仅使用已授权现有素材。'}
    except _INPUT_ERRORS as exc:
        return {'schema_version':1,'status':'blocked','blocked_reasons':[str(exc)],'read_only':True}
