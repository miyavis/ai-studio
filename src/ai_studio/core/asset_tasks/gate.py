"""Resolve task dependencies against actual approved visual_assets, never auto-approve."""
from __future__ import annotations
import json
from pathlib import Path, PureWindowsPath
import re
import stat

from .dag import plan_asset_dag
from ai_studio.core.production.assets import _read_image

_COLLECTION = {'character':'characters','wardrobe':'characters','expression':'characters',
               'scene':'scenes','prop':'props','style':'styles'}
_HASH = re.compile(r'[0-9a-f]{64}\Z')


def _regular(path, *, directory=False):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0):
        raise ValueError('素材任务不接受符号链接、联接或重解析点')
    if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
        raise ValueError('素材任务路径类型不正确')
    return info


def _no_duplicates(pairs):
    obj={}
    for k,v in pairs:
        if k in obj: raise ValueError('project.json 存在重复字段: '+k)
        obj[k]=v
    return obj


def load_project(project_dir):
    root=Path(project_dir).absolute()
    _regular(root,directory=True)
    root=root.resolve(strict=True)
    source=root/'project.json'; _regular(source)
    with source.open('rb') as f: raw=f.read((8<<20)+1)
    if len(raw)>8<<20: raise ValueError('project.json 超过 8 MiB')
    project=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_no_duplicates)
    if not isinstance(project,dict): raise ValueError('project.json 必须是对象')
    return root,project,raw


def _safe_image_path(root, raw):
    if not isinstance(raw,str) or not raw or any(x in raw for x in ('\x00',':')):
        raise ValueError('参考图必须使用工程内相对路径')
    parts=PureWindowsPath(raw).parts
    if PureWindowsPath(raw).anchor or not parts or any(p in ('.','..') or p.rstrip(' .')!=p for p in parts):
        raise ValueError('参考图必须是规范的工程内路径')
    path=root
    for i,part in enumerate(parts):
        path=path/part; _regular(path,directory=i<len(parts)-1)
    if path.resolve(strict=True)!=path:
        raise ValueError('参考图路径存在别名')
    return path.relative_to(root).as_posix()


def _verify_generated(root, task, reference, dependency_pins):
    from .ledger import verify_promoted
    return verify_promoted(root,task,reference,dependency_pins=dependency_pins)


def reference_matches(card,ref,task):
    if not isinstance(ref,dict) or ref.get('approved',card.get('approved')) is not True:
        return False
    # A card can contain generated character, wardrobe and expression tasks.
    # Scope well-formed generated references to their own task identity before
    # matching selectors. Imports/malformed provenance keep the old ambiguity
    # checks; selected generated entries still require exact ledger verification.
    provenance=ref.get('asset_task')
    if isinstance(provenance,dict):
        tid=provenance.get('task_id')
        fingerprint=provenance.get('fingerprint')
        attempt=provenance.get('attempt_id')
        approval=provenance.get('approval_id')
        if (tid!=task['task_id']
                and all(isinstance(x,str) and _HASH.fullmatch(x) for x in (tid,fingerprint,approval))
                and isinstance(attempt,str) and re.fullmatch(r'[0-9a-f]{32}',attempt)
                and ref.get('path')==f'output/asset_tasks/{tid}/{fingerprint}/attempts/{attempt}/candidate.png'):
            return False
    return all(isinstance(ref.get(k,card.get(k) if k in ('outfit','version') else None),str)
               and ref.get(k,card.get(k) if k in ('outfit','version') else None).strip().casefold()==v.casefold()
               for k,v in task['variant'].items())


def _reference(project,root,task,dependency_pins):
    """Return status, bound reference, and reason. Registry is the source of truth."""
    collection=_COLLECTION[task['kind']]
    library=project.get('visual_assets') or {}
    if not isinstance(library,dict): return 'blocked',None,'visual_assets 必须是对象'
    cards=library.get(collection,{})
    if not isinstance(cards,dict): return 'blocked',None,'素材分类必须是对象'
    card=cards.get(task['asset_id'])
    if card is None: return 'pending',None,'素材卡尚未登记'
    if not isinstance(card,dict) or not isinstance(card.get('references'),list):
        return 'blocked',None,'素材卡 references 必须是列表'
    matching=[]
    for raw in card['references']:
        ref={'path':raw} if isinstance(raw,str) else raw
        if not isinstance(ref,dict): return 'blocked',None,'参考记录无效'
        if reference_matches(card,ref,task):
            matching.append(ref)
    if not matching: return 'pending',None,'该版本尚无批准参考图'
    if len(matching)!=1: return 'blocked',None,'同一任务选择了多个批准参考，请明确版本/视角'
    ref=matching[0]
    if not isinstance(ref.get('sha256'),str) or not _HASH.fullmatch(ref['sha256']):
        return 'pending',None,'参考图需要固定的小写 SHA-256'
    try:
        path=_safe_image_path(root,ref.get('path'))
        reserved=tuple(x.casefold() for x in PureWindowsPath(path).parts[:2])==('output','asset_tasks')
        if reserved or 'asset_task' in ref:
            try:
                verified=_verify_generated(root,task,ref,dependency_pins)
                if verified is False: raise ValueError('素材晋升记录不匹配')
            except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
                return 'stale',None,str(exc)
        elif dependency_pins and ref.get('asset_dependencies') != dependency_pins:
            return 'stale',None,'导入的派生素材需明确批准并记录当前全部上游路径及 SHA-256'
        record=_read_image(root,{**ref,'path':path},'approved_asset',require_upright=True)
        if record['sha256']!=ref['sha256'] or record['path']!=path: raise ValueError('参考图实际字节/路径不符')
        return 'approved',{k:record[k] for k in ('path','sha256','width','height','format')},None
    except (OSError,ValueError,TypeError,RuntimeError,KeyError) as exc:
        return 'stale',None,str(exc)


def asset_status(project,root,*,dag=None,only_ids=None,include_ledger=False):
    root=Path(root).resolve(strict=True)
    dag=plan_asset_dag(project) if dag is None else dag
    if dag.get('status')!='ready':
        return {**dag,'all_approved':dag.get('status')=='disabled'}
    tasks=dag['tasks']; indexed={t['task_id']:t for t in tasks}
    if only_ids is not None:
        needed=set()
        def visit(tid):
            if tid in needed: return
            if tid not in indexed: raise ValueError('未知素材任务依赖')
            needed.add(tid)
            for dep in indexed[tid]['dependencies']: visit(dep)
        for tid in only_ids: visit(tid)
        tasks=[t for t in tasks if t['task_id'] in needed]
    resolved={}; rows=[]
    for task in tasks:
        pins={}; missing=[]
        for dep in task['dependencies']:
            prior=resolved.get(dep)
            if prior is None or prior['status']!='approved': missing.append(dep)
            else: pins[dep]={k:prior['reference'][k] for k in ('path','sha256')}
        if missing:
            state,reference,reason='blocked',None,'上游素材未批准或已失效: '+', '.join(missing)
        else:
            state,reference,reason=_reference(project,root,task,pins)
        row={**task,'status':state,'reference':reference,'dependency_pins':pins,'reasons':[reason] if reason else []}
        if include_ledger and not missing:
            try:
                from .ledger import read_task
                row['history']=read_task(root,task,dependency_pins=pins)
            except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
                row['history_error']=str(exc)
        rows.append(row); resolved[task['task_id']]=row
    return {**dag,'tasks':rows,'all_approved':all(t['status']=='approved' for t in rows)}


class AssetPlanningSnapshot:
    """Snapshot scoped to a single fresh planning read; never pass to execution."""

    def __init__(self, project, root):
        self._project = project
        self._root = Path(root).resolve(strict=True)
        self._dag = plan_asset_dag(project)
        self._status = asset_status(project, self._root, dag=self._dag)
        self._finished = False
        if self._dag.get('status') == 'ready':
            self._shots = {shot['shot_id']: shot for shot in project['shots']}
            self._requirements = {req['shot_id']: req for req in self._dag['shot_requirements']}
            self._rows = {row['task_id']: row for row in self._status['tasks']}
            self._order = {tid: i for i, tid in enumerate(self._rows)}
            self._closures = {}

    def _binding(self, project, shot, root):
        if self._finished or project is not self._project or Path(root).absolute() != self._root:
            raise ValueError('素材计划快照只用于原始只读请求')
        if self._dag.get('status') != 'ready':
            return self._dag, False, None, []
        sid = shot.get('shot_id')
        member = self._shots.get(sid) == shot
        req = self._requirements.get(sid) if member else None
        if req is None:
            return self._dag, member, None, []
        direct = tuple(req['task_ids'])
        if direct not in self._closures:
            needed = set()
            pending = list(direct)
            while pending:
                tid = pending.pop()
                if tid not in needed:
                    needed.add(tid)
                    pending.extend(self._rows[tid]['dependencies'])
            self._closures[direct] = [self._rows[tid] for tid in sorted(needed, key=self._order.__getitem__)]
        return self._dag, member, req, self._closures[direct]

    def finish(self):
        """Revalidate current files and provenance, retaining the one resolved DAG."""
        if self._finished:
            raise ValueError('素材计划快照不得跨请求复用')
        self._finished = True
        current = asset_status(self._project, self._root, dag=self._dag)
        if current != self._status:
            raise ValueError('素材文件或审批在规划期间变化；请重新规划')
        return current


def shot_gate(project,shot,root,asset_plan,*,_snapshot=None):
    if _snapshot is not None:
        dag, member, req, scoped_rows = _snapshot._binding(project, shot, root)
    else:
        dag = plan_asset_dag(project)
        member = False
        req = None
        scoped_rows = []
        if dag.get('status') == 'ready':
            member = any(item==shot for item in project.get('shots',[]))
            if member:
                req = next((s for s in dag['shot_requirements'] if s['shot_id']==shot.get('shot_id')),None)
            if req is not None:
                scoped_rows = asset_status(project, root, dag=dag, only_ids=req['task_ids'])['tasks']
    if dag.get('status')=='disabled': return None
    if dag.get('status')!='ready':
        return {'status':'blocked','blocked_reasons':dag.get('blocked_reasons') or ['素材 DAG 无效']}
    if not member:
        return {'status':'blocked','blocked_reasons':['必须使用当前项目内镜头，重新规划']}
    if req is None: return {'status':'blocked','blocked_reasons':['镜头不在素材 DAG 中']}
    rows={t['task_id']:t for t in scoped_rows}; reasons=[]; pins=[]; consumed=[]
    for t in scoped_rows:
        if t['status']!='approved':
            reasons.append(f"{t['kind']}/{t['asset_id']} {t['variant']}: " + '; '.join(t['reasons']))
        else:
            pins.append({'task_id':t['task_id'],'fingerprint':t['fingerprint'],**t['reference']})
    for tid in req['reference_task_ids']:
        t=rows.get(tid)
        if not t or t['status']!='approved': continue
        pin=t['reference']
        if not any(r.get('asset_id')==t['asset_id'] and r.get('path')==pin['path'] and r.get('sha256')==pin['sha256']
                   for r in asset_plan.get('refs',[])):
            reasons.append(f"已批准的素材 {t['asset_id']} 未进入本镜实际参考绑定，请明确选择；不能静默忽略")
        else: consumed.append(tid)
    return {'status':'blocked' if reasons else 'ready','blocked_reasons':reasons,
            'task_pins':pins,'reference_task_ids':consumed,
            'authoring_only_task_ids':sorted(set(req['task_ids'])-set(req['reference_task_ids']))}


def require_legacy_asset_tasks_safe(project):
    # Legacy entry points bypass task gates. Never silently ignore an opt-in.
    settings=project.get('production') if isinstance(project,dict) else None
    if isinstance(settings,dict):
        for key in ('asset_tasks','flow'):
            if key not in settings: continue
            spec=settings[key]
            if spec is not False and not (isinstance(spec,dict) and spec.get('enabled') is False):
                raise ValueError(f'production.{key} 须通过素材任务与视觉导演审批入口执行，旧流水线不支持该闸门')
