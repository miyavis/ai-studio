"""Explicit approvals and optional reversible visual_assets registration."""
from __future__ import annotations
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .dag import plan_asset_dag
from .gate import asset_status, load_project, reference_matches
from .ledger import review_candidate, approve_candidate, promote_candidate, verify_promoted
from .ledger import storage

_SELECTORS={'characters':{'view','outfit','expression','version'},'scenes':{'view','version'},
            'props':{'state','view','version'},'styles':{'version'}}


def plan(project_dir, *, history=False):
    root,project,_=load_project(project_dir)
    return asset_status(project,root,include_ledger=history)


def _context(project_dir, task_id):
    storage.ident(task_id,64,'asset task ID')
    root,project,raw=load_project(project_dir)
    dag=plan_asset_dag(project)
    storage.fail(dag['status']=='ready','素材 DAG 无效或未启用: '+'; '.join(dag.get('blocked_reasons',[])))
    task=next((t for t in dag['tasks'] if t['task_id']==task_id),None)
    storage.fail(task is not None,'未知素材任务，请重新规划')
    rows=asset_status(project,root,dag=dag,only_ids={task_id})['tasks']
    gated=next(t for t in rows if t['task_id']==task_id)
    pins=gated['dependency_pins']
    storage.fail(set(pins)==set(task['dependencies']),'素材上游批准失效，先处理依赖')
    return root,project,raw,task,pins


def candidate_action(project_dir, task_id, attempt_id, action, approval_id=None, *, apply=False, supersede=False,
                     expected_project_sha256=None):
    root,project,raw,task,pins=_context(project_dir,task_id)
    def check_revision(current):
        if expected_project_sha256 is not None:
            storage.fail(storage.sha(current)==expected_project_sha256,
                         'project.json 已变化，请刷新工程重试')
    check_revision(raw)
    if supersede and not apply: raise ValueError('--supersede 必须和 --apply 一起使用')
    def validate_current():
        _,_,fresh_raw,fresh,now=_context(root,task_id)
        check_revision(fresh_raw)
        storage.fail(fresh['fingerprint']==task['fingerprint'] and now==pins,
                     '素材任务或上游批准已变化，请重新规划')
        return True
    if action=='review':
        return review_candidate(root,task,attempt_id,dependency_pins=pins,validate_current=validate_current)
    if action=='approve':
        return approve_candidate(root,task,attempt_id,approval_id,dependency_pins=pins,validate_current=validate_current)
    if action!='promote': raise ValueError('未知素材候选操作')
    result=promote_candidate(root,task,attempt_id,approval_id,dependency_pins=pins,validate_current=validate_current)
    entry=result['registry_entry']
    if not apply:
        return {**result,'registered':False,'next_step':'确认登记条目后使用 --apply 或人工追加完全相同的 visual_assets 条目；仅晋升记录不满足闸门。'}
    # Lock cooperative writers, keep original bytes, and reject concurrent edits. No silent superseding.
    with storage.claim(root,'output/asset_tasks/registry',create=True) as acquired:
        storage.fail(acquired,'另一素材登记正在执行，稍后重试')
        _,now,now_raw=load_project(root)
        storage.fail(now_raw==raw,'项目在审核/登记期间更改，请重新检查后执行')
        proposed=copy.deepcopy(now)
        library=proposed.setdefault('visual_assets',{})
        storage.fail(isinstance(library,dict),'visual_assets 无效')
        collection=entry['collection']; cards=library.setdefault(collection,{})
        storage.fail(isinstance(cards,dict),'素材集合无效')
        card=cards.setdefault(entry['asset_id'],{'references':[]})
        storage.fail(isinstance(card,dict) and isinstance(card.get('references'),list),'素材卡 references 无效')
        refs=card['references']; new=entry['reference']
        if new not in refs:
            matching=[]
            for i,r in enumerate(refs):
                normalized={'path':r} if isinstance(r,str) else r
                if reference_matches(card,normalized,task['variant']): matching.append(i)
            if matching:
                storage.fail(supersede and len(matching)==1,'已有匹配的批准参考，拒绝覆盖；需明确版本或 --apply --supersede')
                old=refs[matching[0]]
                storage.fail(isinstance(old,dict),'旧引用需人工规范化，不能自动替换')
                metadata={k:old.get(k,card.get(k) if k in ('outfit','version') else None) for k in _SELECTORS[collection]}
                metadata={k:v for k,v in metadata.items() if v is not None}
                storage.fail(set(metadata)==set(task['variant']) and all(isinstance(v,str) and v.strip().casefold()==task['variant'][k] for k,v in metadata.items()),'旧引用匹配范围更广，需限定版本后人工处理')
                refs[matching[0]]={**old,'approved':False}
            refs.append(new)
        proposed_state=asset_status(proposed,root,only_ids={task_id})
        target=next(t for t in proposed_state['tasks'] if t['task_id']==task_id)
        storage.fail(target['status']=='approved' and target['reference']['path']==new['path']
                     and target['reference']['sha256']==new['sha256'],'拟登记引用不满足当前任务闸门')
        if proposed==now:
            return {**result,'registered':True,'changed':False}
        backup='output/asset_tasks/registry/backups/'+hashlib.sha256(raw).hexdigest()+'.project.json'
        def unchanged():
            validate_current()
            verify_promoted(root,task,new,dependency_pins=pins)
            _,_,current=load_project(root)
            storage.fail(current==raw,'项目文件并发变化，拒绝改写')
        storage.publish(root,backup,raw,guard=unchanged)
        data=(json.dumps(proposed,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')
        if raw.startswith(b'\xef\xbb\xbf'): data=b'\xef\xbb\xbf'+data
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=root,prefix='.asset-registry-',suffix='.tmp',delete=False) as f:
                tmp=Path(f.name); f.write(data); f.flush(); os.fsync(f.fileno())
            unchanged()
            os.replace(tmp,root/'project.json')
        finally:
            if tmp is not None: tmp.unlink(missing_ok=True)
        _,final,final_raw=load_project(root)
        storage.fail(final_raw==data,'项目登记后发现外部编辑，请查看备份和当前项目')
        final_state=asset_status(final,root,only_ids={task_id})
        final_task=next(t for t in final_state['tasks'] if t['task_id']==task_id)
        storage.fail(final_task['status']=='approved','登记后素材闸门未通过，请查看备份')
        return {**result,'registered':True,'changed':True,'project_backup':backup}
