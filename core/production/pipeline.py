"""Approval and provenance boundary for the opt-in local visual pipeline."""
from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
import time
import uuid

from PIL import Image


class Blocked(ValueError):
    """A user-actionable checkpoint that must not lead to rendering."""


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                       separators=(',', ':')) + '\n').encode('utf-8')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _file_sha(path):
    with path.open('rb') as f:
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(block)
        return digest.hexdigest()


def _path(root, relative):
    win = PureWindowsPath(relative)
    if (not isinstance(relative, str) or win.anchor or not win.parts or '..' in win.parts
            or '\x00' in relative or any(':' in part for part in win.parts)):
        raise Blocked('路径必须是工程内的相对路径')
    current = root
    for part in win.parts:
        current = current / part
        if current.is_symlink():
            raise Blocked('不接受符号链接: ' + str(relative))
    return current


def _new(path, data):
    """Publish a complete immutable file; never replace an existing one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        try:
            os.link(tmp, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
                raise Blocked('已冻结的记录内容不符: ' + path.name)
    finally:
        tmp.unlink(missing_ok=True)


def _id(value, length, label):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{%d}' % length, value):
        raise Blocked(f'{label} 必须是完整的 {length} 位小写十六进制 ID')
    return value


def _shot_id(sid):
    if type(sid) is not int or sid < 1:
        raise Blocked('shot_id 必须为正整数')
    return sid


def _formal_rows(project, root):
    from core.review.quality import storyboard_durations
    from core.review.storyboard import prepare_formal_storyboard
    _path(root, 'output/镜头时长.json')  # do not follow timing overrides outside project
    snapshot = prepare_formal_storyboard(project, root, storyboard_durations(root))
    timeline = json.loads(snapshot.documents['timeline.json'])
    return {r['shot_id']: {**snapshot.record, **{k: r[k] for k in
            ('approved_image_sha256', 'start', 'end', 'duration')}} for r in timeline['shots']}


def _align_formal(formal, source, timing):
    if formal['approved_image_sha256'] != (source or {}).get('sha256'):
        raise Blocked('生产首帧与正式分镜中本镜已选首帧的 SHA-256 不同')
    fps = timing['fps']
    # Formal timeline prints seconds to 6 decimals; each boundary may also have
    # moved half a frame when rounded to this route's integer video timebase.
    epsilon = 0.5 + fps * 0.000001
    if (abs(formal['start'] * fps - timing['start_frame']) > epsilon
            or abs(formal['end'] * fps - timing['end_frame']) > epsilon
            or abs(formal['duration'] - timing['duration']) * fps > epsilon):
        raise Blocked('生产帧窗/时长与正式分镜本镜的已审时间不一致')


def _context(project_dir, *, _image_contracts=None, _reuse_asset_snapshot=False):
    from .assets import plan_assets
    from .routing import plan_route

    root = Path(project_dir).resolve(strict=True)
    raw = _path(root, 'project.json').read_bytes()
    project = json.loads(raw.decode('utf-8-sig'))
    if (not isinstance(project, dict) or not isinstance(project.get('production'), dict)
            or project['production'].get('enabled') is not True):
        raise Blocked('仅用于已明确设置 production.enabled: true 的工程')
    shots = project.get('shots')
    if not isinstance(shots, list) or not shots or any(not isinstance(s, dict) for s in shots):
        raise Blocked('shots 必须是非空镜头对象列表')
    from . import director_phase
    director = director_phase.settings(project)
    director_snapshot = director_phase.frame_snapshot(root, project, director) if director else None
    ids = [_shot_id(s.get('shot_id')) for s in shots]
    if len(ids) != len(set(ids)):
        raise Blocked('镜号重复')
    snapshot = None
    if _reuse_asset_snapshot and "asset_tasks" in project["production"]:
        from core.asset_tasks.gate import AssetPlanningSnapshot
        snapshot = AssetPlanningSnapshot(project, root)
    flow_review = None
    if 'flow' in project['production']:
        from core.asset_tasks.flows import flow_intent
        flow_review = flow_intent(project,root)
    records = []
    formal_rows, formal_error = None, None
    for shot in sorted(shots, key=lambda s: s['shot_id']):
        assets = plan_assets(project, shot, root)
        planning = {}
        if snapshot is not None:
            planning["_asset_snapshot"] = snapshot
        if flow_review is not None:
            planning["_flow_snapshot"] = flow_review
        if _image_contracts is not None:
            planning["_image_contracts"] = _image_contracts
        if director_snapshot is not None:
            planning["_director_snapshot"] = director_snapshot
        route = plan_route(project, shot, root, assets, **planning)
        reasons = [*assets.get('blocked_reasons', []), *assets.get('warnings', []),
                   *route.get('blocked_reasons', [])]
        if assets.get('status') != 'ready' or route.get('status') != 'ready':
            reasons.append('素材或路由尚未就绪')
        video_source = route.get('director_source') or assets.get('source') or {}
        if route.get('media_type') == 'video' and video_source.get('role') != 'storyboard_frame':
            reasons.append('视频必须显式绑定本镜头待审分镜帧（source），不能用角色参考图代替')
        formal = None
        quality = project.get('quality') or {}
        if (route.get('media_type') == 'video' and not route.get('director_source')
                and isinstance(quality, dict) and quality.get('enabled') and quality.get('storyboard_review')):
            if formal_rows is None and formal_error is None:
                try:
                    formal_rows = _formal_rows(project, root)
                except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                    formal_error = str(exc)
            if formal_error is not None:
                reasons.append('无法匹配 0.4 正式分镜：' + formal_error)
            else:
                formal = formal_rows[shot['shot_id']]
                try:
                    _align_formal(formal, assets.get('source'), route['timing'])
                except Blocked as exc:
                    reasons.append(str(exc))
        dialogue = None
        settings = shot.get('production')
        if isinstance(settings, dict) and 'dialogue' in settings:
            from core.director.dialogue import plan_dialogue
            try:
                dialogue = plan_dialogue(project, shot, root)
            except (ValueError, TypeError, OSError, RuntimeError, KeyError) as exc:
                dialogue = {'status':'blocked','binding_status':'advisory_only','findings':[
                    {'severity':'blocked','code':'dialogue_invalid','message':str(exc)}]}
            if not isinstance(dialogue, dict) or dialogue.get('status') == 'blocked':
                reasons.append('对白导演计划无效或已批准输入未就绪')
        records.append({'shot_id': shot['shot_id'], 'formal_storyboard': formal, 'shot_sha256': _sha(_bytes(shot)), 'shot': shot,
                        'assets': assets, 'route': route,
                        'status': 'blocked' if reasons else 'ready', 'blocked_reasons': reasons})
        if dialogue is not None:
            records[-1]['dialogue'] = dialogue
    plan = {'schema_version': 1, 'scope': 'local-visual-only', 'project_sha256': _sha(raw),
            'status': 'ready' if all(r['status'] == 'ready' for r in records) else 'blocked',
            'shots': records}
    if director:
        plan['director_phase'] = director['phase']
        if director_snapshot is not None:
            plan['director_storyboard'] = {'frames_id': director_snapshot['id'],
                                           'still_plan_id': director_snapshot['plan']['plan_id']}
    if any('director_camera' in r['route'] for r in records):
        from core.director.sequence import review_sequence
        plan['camera_sequence_review'] = review_sequence(
            (r['shot_id'], r['route'].get('director_camera', {}).get('camera')) for r in records)
    if any(isinstance(r['shot'].get('production'), dict)
           and 'continuity' in r['shot']['production'] for r in records):
        from core.director.continuity import review_continuity
        continuity = review_continuity(records)
        if continuity is not None:
            plan['continuity_review'] = continuity
    if any('dialogue' in row for row in records):
        plan['dialogue_review'] = {'basis':'authored-timing-and-approved-source-not-rendered-lips',
            'shots':[{'shot_id':row['shot_id'], **row['dialogue']} for row in records if 'dialogue' in row]}
    if 'asset_tasks' in project['production']:
        from core.asset_tasks.gate import asset_status
        task_plan = snapshot.finish() if snapshot is not None else asset_status(project,root)
        if snapshot is not None and _path(root, "project.json").read_bytes() != raw:
            raise Blocked("素材规划期间工程已发生变更，请重新规划")
        if task_plan['status'] != 'disabled':
            plan['asset_task_review'] = task_plan
            if task_plan['status'] == 'blocked':
                plan['status'] = 'blocked'
    if flow_review is not None:
        plan['production_flow'] = flow_review
        if flow_review.get('formal_ready') is not True: plan['status'] = 'blocked'
    plan['plan_id'] = _sha(_bytes(plan))
    return root, project, plan


def plan_project(project_dir):
    return _context(project_dir, _reuse_asset_snapshot=True)[2]


def _select(plan, sid):
    _shot_id(sid)
    for record in plan['shots']:
        if record['shot_id'] == sid:
            return record
    raise Blocked('没有这个镜号')


def _match(plan, pid):
    _id(pid, 64, 'plan_id')
    if pid != plan['plan_id']:
        raise Blocked('计划已过期：请重新运行 plan 和 review')
    if plan['status'] != 'ready':
        raise Blocked('计划有未解决的素材、路由或分镜问题，请查看 plan 的 blocked_reasons')


def _preview(root, asset):
    data = _path(root, asset['path']).read_bytes()
    if _sha(data) != asset['sha256']:
        raise Blocked('预览素材已发生变化，请重新规划')
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((480, 320))
        out = io.BytesIO()
        image.convert('RGB').save(out, format='PNG')
    return base64.b64encode(out.getvalue()).decode('ascii')


def _page(root, plan):
    esc = lambda value: html.escape(str(value), quote=True)
    page = ['<!doctype html><meta charset=utf-8><title>视觉生产计划审核</title>',
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:">',
            '<h1>视觉生产计划审核</h1><p>计划 ID：<code>' + esc(plan['plan_id']) + '</code></p>',
            '<p>逐镜核对真实源帧、角色、场景、控制图、遮罩、帧范围和配置。批准仅针对本页及这些输入的确切版本。</p>']
    if 'camera_sequence_review' in plan:
        checks = plan['camera_sequence_review']
        page.append('<h2>镜头导演连续性复核</h2><p>仅检查声明的机位与镜头意图，不检测实际画面。</p>')
        for finding in checks['findings']:
            ids = '、'.join(map(str, finding['shot_ids']))
            page.append('<p>镜 ' + esc(ids) + ' [' + esc(finding['code']) + ']：' + esc(finding['message']) + '</p>')
        if not checks['findings']:
            page.append('<p>没有触发提示，不代表已验证成片。</p>')
        for g in checks['geometry']:
            page.append('<p>镜 ' + esc(g['shot_id']) + '：水平视场 ' + esc(g['horizontal_fov_deg'])
                        + '°，目标距离 ' + esc(g['target_distance_m']) + ' m，目标平面宽 '
                        + esc(g['frame_width_at_target_m']) + ' m。</p>')
    if 'production_flow' in plan:
        page.append('<h2>双生产流程时间轴审核</h2><p>按所选 MV/动画模式检查已有素材、作者时间轴及正式镜头就绪状态；不生成或改写音频。</p><pre>'
                    + esc(json.dumps(plan['production_flow'],ensure_ascii=False,sort_keys=True,indent=2)) + '</pre>')
    if 'asset_task_review' in plan:
        page.append('<h2>素材任务依赖审核</h2><p>基于实际注册且已批准的素材和文件摘要；道具/风格任务未绑定到图像时仅属作者依赖。</p><pre>'
                    + esc(json.dumps(plan['asset_task_review'],ensure_ascii=False,sort_keys=True,indent=2)) + '</pre>')
    if 'dialogue_review' in plan:
        page.append('<h2>对白与口型导演（作者时间轴）</h2><p>审核批准输入和说话人意图。此视觉路线不绑定、复制或生成音频，也不能保证真实口型对齐。</p><pre>'
                    + esc(json.dumps(plan['dialogue_review'],ensure_ascii=False,sort_keys=True,indent=2)) + '</pre>')
    if 'continuity_review' in plan:
        page.append('<h2>跨镜连续性审核</h2><p>锁定已审参考输入和作者记录的镜头状态，不代表自动识别成片角色或服装。</p><pre>'
                    + esc(json.dumps(plan['continuity_review'], ensure_ascii=False, sort_keys=True, indent=2)) + '</pre>')
    cache = {}
    for record in plan['shots']:
        assets = record['assets']
        page.append('<h2>镜头 ' + esc(record['shot_id']) + '</h2>')
        director = record['route'].get('director_camera')
        if director:
            movement = director['camera'].get('movement')
            if movement:
                page.append('<p>运镜意图（仅复核，不改变视频）：' + esc(movement) + '</p>')
            if director['approved_prompt'] is not None:
                page.append('<h3>已绑定的静帧正向提示词</h3><pre>' + esc(director['approved_prompt']) + '</pre>')
        for asset in [record['route'].get('director_source') or assets.get('source'),
                      record['route'].get('director_tail'), *assets.get('refs', []),
                      *assets.get('controls', {}).values(), assets.get('mask')]:
            if asset:
                key = (asset['path'], asset['sha256'])
                if key not in cache:
                    cache[key] = _preview(root, asset)
                page.append('<figure><img alt="' + esc(asset['binding']) + '" src="data:image/png;base64,'
                            + cache[key] + '"><figcaption>' + esc(asset['binding']) + ': ' + esc(asset['path'])
                            + ' · ' + esc(asset['sha256']) + '</figcaption></figure>')
        page.append('<details open><summary>镜头、素材及路由</summary><pre>'
                    + esc(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2)) + '</pre></details>')
    return ''.join(page).encode('utf-8')


def _review(root, plan, mode):
    pid = plan['plan_id']
    directory = f'output/production/reviews/{pid}'
    index = _path(root, directory + '/index.html')
    manifest = _path(root, directory + '/plan.json')
    approval = _path(root, directory + '/approval.json')
    if mode != 'review' and (not index.is_file() or not manifest.is_file()):
        raise Blocked('尚未生成可见审核页：请先运行 review 并查看源帧/素材')
    page = _page(root, plan)
    data = _bytes(plan)
    if mode == 'review':
        _new(manifest, data)
        _new(index, page)
    elif manifest.read_bytes() != data or index.read_bytes() != page:
        raise Blocked('审核页或清单与当前计划不匹配；禁止渲染')
    decision = _bytes({'plan_id': pid, 'page_sha256': _sha(page), 'plan_sha256': _sha(data),
                       'decision': 'explicit-human-approval'})
    if mode == 'approve':
        _new(approval, decision)
    elif mode == 'check' and (not approval.is_file() or approval.read_bytes() != decision):
        raise Blocked('尚未明确批准本计划')
    return {'status': 'approved' if mode == 'approve' else 'review', 'plan_id': pid,
            'path': index.relative_to(root).as_posix()}


def review_project(project_dir, pid, *, approve=False):
    root, _, plan = _context(project_dir)
    _match(plan, pid)
    return _review(root, plan, 'approve' if approve else 'review')


def _attempt_dir(root, pid, sid):
    return _path(root, f'output/production/attempts/{_id(pid, 64, "plan_id")}/{_shot_id(sid)}')


def _receipts(root, pid, sid):
    folder = _attempt_dir(root, pid, sid)
    receipts = []
    if not folder.is_dir():
        return receipts
    for p in sorted(folder.iterdir()):
        aid = _id(p.name, 32, 'attempt_id')
        start = _path(root, (p/'started.json').relative_to(root).as_posix())
        if not start.is_file():
            raise Blocked('尝试记录缺失：' + aid)
        initial = json.loads(start.read_text(encoding='utf-8'))
        if not isinstance(initial, dict) or (initial.get('plan_id'), initial.get('shot_id'), initial.get('attempt_id')) != (pid, sid, aid):
            raise Blocked('尝试标识与路径不符')
        end = _path(root, (p/'result.json').relative_to(root).as_posix())
        if end.exists():
            stored = json.loads(end.read_text(encoding='utf-8'))
            data = stored['receipt']
            if not isinstance(data, dict) or _sha(_bytes(data)) != stored['sha256'] or any(data.get(k) != v for k,v in initial.items() if k != 'status'):
                raise Blocked('尝试结果损坏：' + aid)
            from .durable import validate_terminal
            validate_terminal(root,p.relative_to(root).as_posix(),initial,data,is_shot=True)
        else:
            from .durable import unresolved
            data = unresolved(root, p.relative_to(root).as_posix(), initial)
        if data.get('status') == 'rendered':
            artifact = data.get('artifact')
            if not isinstance(artifact, dict):
                raise Blocked('成功尝试缺少候选文件')
            _candidate_path(root, data['shot_id'], data.get('render_id'), artifact)
        receipts.append(data)
    return sorted(receipts, key=lambda r: (r['started_ns'], r['attempt_id']))


def _candidate_path(root, sid, rid, artifact):
    _id(rid, 32, 'render_id')
    path = _path(root, artifact['path'])
    directory = _path(root, f'output/production/candidates/{_shot_id(sid)}/{rid}')
    if path.parent != directory or path.stem != 'candidate':
        raise Blocked('候选路径与不可变渲染记录不符')
    return path


def _artifact(root, record):
    path = _path(root, record['path'])
    if not path.is_file() or _file_sha(path) != record.get('sha256'):
        raise Blocked('候选文件缺失或摘要不匹配，请检查原始产物')
    return path


class _ApprovedClient:
    """Recheck approval at the side-effect boundaries, including after live preflight."""
    def __init__(self, client, validate):
        self._client = client
        self._validate = validate
        self._validated_upload = False

    def capabilities(self):
        return self._client.capabilities()

    def upload_image(self, path):
        if not self._validated_upload:
            self._validate()
            self._validated_upload = True
        return self._client.upload_image(path)

    def submit(self, graph):
        self._validate()
        return self._client.submit(graph)

    def wait(self, job):
        return self._client.wait(job)

    def read_output(self, entry):
        return self._client.read_output(entry)


def render_shot(project_dir, sid, pid, *, client=None, new_take=False, acknowledge_unconfirmed=None, acknowledge_prior_job=None):
    from .routing import execute_route, LocalVisualClient
    from . import durable
    from .shot_recovery import approved_context, lock_dir, same_effect_pending, inspect_job
    from core.asset_tasks.ledger import storage

    root, project, plan, record = approved_context(project_dir, sid, pid)
    route = record['route']
    def still_approved():
        approved_context(root, sid, pid)
    with storage.claim(root, lock_dir(sid), create=True) as acquired:
        if not acquired:
            raise Blocked('镜头正在渲染或恢复')
        still_approved()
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
                        'blocked_reasons', 'reason', 'error'):
                if key in result:
                    receipt[key] = result[key]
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
    if route.get('render_mode') in ('h3-director-i2v', 'h3-director-fl2va', 'pika-dialogue-take'):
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
    results, counts, all_attempts = [], {}, []
    for row in rows:
        attempts = _receipts(root, plan['plan_id'], row['shot_id'])
        for a in attempts:
            counts[a['status']] = counts.get(a['status'], 0) + 1
        all_attempts.extend(attempts)
        latest = next((x for x in reversed(attempts) if x['status'] == 'rendered'
                       and (aid is None or x['attempt_id'] == aid)), None)
        if aid is not None and latest is None:
            raise Blocked('指定候选未成功渲染或不在当前计划中')
        results.append(_inspect(root, project, row, attempts, latest, contracts.get(row["shot_id"])))
    out = {'scope': 'current-plan-only', 'plan_id': plan['plan_id'], 'results': results, 'attempt_counts': counts}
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
        # Check the reviewed source and final bytes again before promoting the staged file.
        _artifact(root, source)
        _artifact(root, finished)
        _, current_project, current = _context(root)
        _match(current, plan['plan_id'])
        _review(root, current, 'check')
        if row['route']['media_type'] == 'video' and not row['route'].get('director_source'):
            from core.review.quality import ensure_storyboard_review
            ensure_storyboard_review(current_project, root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        _path(root, destination)
        os.link(temp_output, dst)
        finished['path'] = dst.relative_to(root).as_posix()
    event = {'status': 'finished', 'delivery_objective_status': objective, 'attempt_id': aid, 'plan_id': plan['plan_id'], 'shot_id': sid,
             'finished_ns': time.time_ns(), 'human_review_acknowledged': accept_review, 'result': finished}
    sealed = _bytes(event)
    _new(_path(root, f'output/production/finishes/{plan["plan_id"]}/{_sha(sealed)}.json'), sealed)
    return event
