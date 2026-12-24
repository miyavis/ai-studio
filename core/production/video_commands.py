"""Authenticated, opt-in local video review and existing-material repair commands."""
from . import pipeline


def _approved_video(project_dir, sid, aid):
    pipeline._id(aid, 32, 'attempt_id')
    root, project, plan = pipeline._context(project_dir)
    row = pipeline._select(plan, sid)
    pipeline._match(plan, plan['plan_id'])
    pipeline._review(root, plan, 'check')
    attempts = pipeline._receipts(root, plan['plan_id'], sid)
    candidate = next((a for a in attempts if a['attempt_id'] == aid and a['status'] == 'rendered'), None)
    if (candidate is None or candidate['route_id'] != row['route']['route_id']
            or row['route'].get('media_type') != 'video' or candidate['artifact'].get('kind') != 'video'):
        raise pipeline.Blocked('指定候选不是当前审批计划的成功视频尝试')
    pipeline._artifact(root, candidate['artifact'])
    return root, project, plan, row, candidate


def lip_qc(project_dir, sid, aid, *, roi=None, observations=None):
    from .lip_sync_qc import inspect_lip_sync

    root, _, _, row, candidate = _approved_video(project_dir, sid, aid)
    dialogue = row.get('dialogue')
    if not isinstance(dialogue, dict) or dialogue.get('status') == 'blocked':
        raise pipeline.Blocked('此镜没有有效的已审核对白导演计划')
    audio = dialogue.get('audio')
    # The separately approved existing recording defines this analysis window.
    if not isinstance(audio, dict):
        return {'status':'needs_review', 'basis':'authored-intent-human-review-only',
                'reason':'无已批准的对白音轨；人工检查静音或画外音镜头的闭嘴意图'}
    return inspect_lip_sync(root, candidate['artifact'], audio,
        speaker=dialogue.get('speaker'), mode=dialogue['mode'], roi=roi, observations=observations,
        window={'video_start':0, 'audio_start':audio['offset_seconds'], 'duration':audio['duration_seconds'],
                'speech_windows':[[w['start_seconds'], w['end_seconds']] for w in dialogue['windows']]})


def _group(row):
    shot = row['shot']
    settings = shot.get('production') or {}
    authored = settings.get('continuity') if isinstance(settings, dict) else None
    if isinstance(authored, dict):
        return ('explicit', authored.get('group')) if isinstance(authored.get('group'), str) else None
    legacy = settings.get('continuity_group') if isinstance(settings, dict) else None
    if isinstance(legacy, str) and legacy:
        return ('legacy', legacy)
    scene = shot.get('scene_id')
    return ('scene', scene) if isinstance(scene, str) and scene else None


def video_qc(project_dir, sid, aid, *, expected_cut=False):
    from .video_continuity import inspect_video_continuity

    root, project, plan, row, candidate = _approved_video(project_dir, sid, aid)
    rows = plan['shots']
    i = next(i for i, r in enumerate(rows) if r['shot_id'] == sid)
    previous = None
    if i and _group(row) is not None and _group(rows[i-1]) == _group(row):
        prior = rows[i-1]
        attempts = pipeline._receipts(root, plan['plan_id'], prior['shot_id'])
        previous_receipt = next((a for a in reversed(attempts) if a['status']=='rendered'
            and a['route_id']==prior['route']['route_id'] and a['artifact'].get('kind')=='video'), None)
        if previous_receipt:
            pipeline._artifact(root, previous_receipt['artifact'])
            previous = previous_receipt['artifact']
    camera = row['route'].get('director_camera', {}).get('camera', {})
    global_qc = project.get('production', {}).get('qc') or {}
    shot_qc = (row['shot'].get('production') or {}).get('qc') or {}
    qc = {**global_qc, **shot_qc}
    return inspect_video_continuity(root, candidate['artifact'], camera_intent=camera.get('movement'),
                                    previous=previous, expect_static=qc.get('expect_static') is True, expected_cut=expected_cut)


def mouth_repair(project_dir, sid, aid, patch, mask, *, start_frame, end_frame, repair_id=None):
    from .mouth_repair import plan_mouth_repair, apply_mouth_repair

    root, _, plan, _, candidate = _approved_video(project_dir, sid, aid)
    if repair_id is None:
        return plan_mouth_repair(root, candidate, patch, mask, start_frame=start_frame, end_frame=end_frame)
    pipeline._id(repair_id, 64, 'repair_id')
    original_pid = plan['plan_id']
    def validate_current():
        _, _, current, _, receipt = _approved_video(root, sid, aid)
        if current['plan_id'] != original_pid or receipt != candidate:
            raise pipeline.Blocked('口部修复期间审批计划或候选变化，停止发布')
        return True
    return apply_mouth_repair(root, candidate, patch, mask, start_frame=start_frame, end_frame=end_frame,
                              expected_repair_id=repair_id, validate_current=validate_current)
