"""Typed review evidence from frozen core records; never serve generated review HTML."""
from __future__ import annotations

import json

from core.asset_tasks.dag import plan_asset_dag
from core.asset_tasks.ledger import storage
from core.production import pipeline


def _image(pin, name):
    return {'kind': 'image', 'name': name, 'path': storage.relative(pin['path']),
            'sha256': storage.ident(pin['sha256'], 64, 'review media SHA-256')}


def asset_evidence(root, result, action):
    path = storage.relative(result['review_path'])
    manifest = storage.document(root, path.removesuffix('/index.html') + '/review.json')
    snap = manifest['snapshot']
    aid = result['approval_id']
    storage.fail(manifest['approval_id'] == aid == storage.sha(storage.encoded(snap))
                 and snap['candidate'] == result['candidate']
                 and snap['task']['task_id'] == action['task_id'] and snap['attempt_id'] == action['attempt_id'],
                 '冻结素材审查凭据与当前候选不匹配')
    media = [_image(snap['candidate'], '素材候选')]
    media += [_image(pin, '已批准上游参考') for pin in snap['dependency_pins'].values()]
    from .action_project import assert_revision, parse_project
    project = parse_project(assert_revision(root, action['revision']))
    dag = plan_asset_dag(project)
    task = next((item for item in dag['tasks'] if item['task_id'] == action['task_id']), None)
    storage.fail(task is not None and task['fingerprint'] == snap['task']['fingerprint'],
                 '素材的当前作者定义与冻结审查不匹配')
    return {'media': media, 'facts': {**snap, 'authored_prompt': task.get('prompt'),
                                    'workflow': task.get('workflow'), 'workflow_sha256': task.get('workflow_sha256')}}


def production_evidence(root, pid, revision):
    rel = f'output/production/reviews/{pid}/plan.json'
    raw = storage.bounded(root, rel, 32 << 20)
    plan = json.loads(raw)
    payload = {key: value for key, value in plan.items() if key != 'plan_id'}
    storage.fail(pipeline._bytes(plan) == raw and plan['plan_id'] == pid
                 and pipeline._sha(pipeline._bytes(payload)) == pid and plan['project_sha256'] == revision
                 and plan['status'] == 'ready', '冻结生产计划与当前审批不匹配')
    media, shots = [], []
    for row in plan['shots']:
        sid, assets = row['shot_id'], row['assets']
        own = [assets.get('source'), *assets.get('refs', []), *assets.get('controls', {}).values(),
               assets.get('mask'), assets.get('tail')]
        media += [_image(pin, f'镜头 {sid} · {pin.get("binding", "参考")}')
                  for pin in own if pin is not None]
        shots.append({key: row[key] for key in ('shot_id', 'shot_sha256', 'shot', 'route',
                                                'formal_storyboard', 'dialogue') if key in row})
    # Public media pins may repeat across shots, but the UI need only fetch bytes once.
    media = list({(row['path'], row['sha256']): row for row in media}.values())
    from .read_model import _scrub
    return {'media': media, 'facts': {'plan_id': pid, 'project_sha256': revision,
                                    'source_media_count': len(media), 'shots': _scrub(shots, root)}}
