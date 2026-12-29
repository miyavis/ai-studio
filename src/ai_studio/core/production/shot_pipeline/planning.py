"""Build the current project plan and validate shot and approval selections."""
from __future__ import annotations

import json
from pathlib import Path

from .evidence import Blocked, _bytes, _id, _path, _sha, _shot_id


def _formal_rows(project, root):
    from ai_studio.core.review.quality import storyboard_durations
    from ai_studio.core.review.storyboard import prepare_formal_storyboard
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
    from ..assets import plan_assets
    from ..routing import plan_route

    root = Path(project_dir).resolve(strict=True)
    raw = _path(root, 'project.json').read_bytes()
    project = json.loads(raw.decode('utf-8-sig'))
    if (not isinstance(project, dict) or not isinstance(project.get('production'), dict)
            or project['production'].get('enabled') is not True):
        raise Blocked('仅用于已明确设置 production.enabled: true 的工程')
    shots = project.get('shots')
    if not isinstance(shots, list) or not shots or any(not isinstance(s, dict) for s in shots):
        raise Blocked('shots 必须是非空镜头对象列表')
    from .. import director_phase
    director = director_phase.settings(project)
    director_snapshot = director_phase.frame_snapshot(root, project, director) if director else None
    ids = [_shot_id(s.get('shot_id')) for s in shots]
    if len(ids) != len(set(ids)):
        raise Blocked('镜号重复')
    snapshot = None
    if _reuse_asset_snapshot and "asset_tasks" in project["production"]:
        from ai_studio.core.asset_tasks.gate import AssetPlanningSnapshot
        snapshot = AssetPlanningSnapshot(project, root)
    flow_review = None
    if 'flow' in project['production']:
        from ai_studio.core.asset_tasks.flows import flow_intent
        flow_review = director_phase.frozen_visual_flow(director_snapshot, flow_intent(project,root))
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
            from ai_studio.core.director.dialogue import plan_dialogue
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
    if project['production'].get('kind') in ('comic', 'mv'):
        from ai_studio.core.director.drama import attach
        attach(plan)
    if director:
        plan['director_phase'] = director['phase']
        if "video_carry_forward" in director:
            plan["video_carry_forward"] = director["video_carry_forward"]
        if director_snapshot is not None:
            plan['director_storyboard'] = {'frames_id': director_snapshot['id'],
                                           'still_plan_id': director_snapshot['plan']['plan_id']}
    if any('director_camera' in r['route'] for r in records):
        from ai_studio.core.director.sequence import review_sequence
        plan['camera_sequence_review'] = review_sequence(
            (r['shot_id'], r['route'].get('director_camera', {}).get('camera')) for r in records)
    if any(isinstance(r['shot'].get('production'), dict)
           and 'continuity' in r['shot']['production'] for r in records):
        from ai_studio.core.director.continuity import review_continuity
        continuity = review_continuity(records)
        if continuity is not None:
            plan['continuity_review'] = continuity
    if any('dialogue' in row for row in records):
        plan['dialogue_review'] = {'basis':'authored-timing-and-approved-source-not-rendered-lips',
            'shots':[{'shot_id':row['shot_id'], **row['dialogue']} for row in records if 'dialogue' in row]}
    if 'asset_tasks' in project['production']:
        from ai_studio.core.asset_tasks.gate import asset_status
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
