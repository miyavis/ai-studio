"""Authenticated, opt-in local video review and existing-material repair commands."""
from . import pipeline


def _approved_video(project_dir, sid, aid, *, allow_layer=False):
    pipeline._id(aid, 32, 'attempt_id')
    root, project, plan = pipeline._context(project_dir)
    row = pipeline._select(plan, sid)
    pipeline._match(plan, plan['plan_id'])
    pipeline._review(root, plan, 'check')
    attempts = pipeline._receipts(root, plan['plan_id'], sid)
    candidate = next((a for a in attempts if a['attempt_id'] == aid and a['status'] == 'rendered'), None)
    if candidate is None and allow_layer:
        from .layer_candidates import get
        candidate = get(root, plan, row, attempts, aid)
    if (candidate is None or candidate.get('plan_id') != plan['plan_id'] or candidate.get('shot_id') != sid
            or candidate['route_id'] != row['route']['route_id']
            or row['route'].get('media_type') != 'video' or candidate['artifact'].get('kind') != 'video'):
        raise pipeline.Blocked('指定候选不是当前审批计划的成功视频尝试')
    pipeline._artifact(root, candidate['artifact'])
    return root, project, plan, row, candidate


def _dialogue_review_scope(plan, row, candidate):
    """Identify the exact currently approved materials, not a claim of sync."""
    dialogue = row.get('dialogue')
    if not isinstance(dialogue, dict) or dialogue.get('status') not in {'ready', 'needs_review'}:
        raise pipeline.Blocked('此镜没有有效的已审核对白导演计划')
    audio = dialogue.get('audio')
    mode = dialogue.get('mode')
    if (mode not in {'dialogue', 'singing', 'voiceover', 'none'}
            or (mode == 'none' and audio is not None)
            or (mode != 'none' and (not isinstance(audio, dict) or audio.get('approved') is not True))):
        raise pipeline.Blocked('对白模式与已批准的现有音轨不一致')
    if audio:
        pipeline._id(audio.get('sha256'), 64, 'audio_sha256')
        audio = {key: audio[key] for key in ('path', 'sha256', 'offset_seconds', 'duration_seconds')}
    artifact = candidate['artifact']
    pipeline._id(artifact.get('sha256'), 64, 'video_sha256')
    scope = {
        'schema_version': 1, 'plan_id': plan['plan_id'], 'shot_id': candidate['shot_id'],
        'route_id': candidate['route_id'], 'attempt_id': candidate['attempt_id'],
        'video': {key: artifact[key] for key in ('path', 'sha256')}, 'audio': audio,
        'mode': mode, 'speaker': dialogue.get('speaker'), 'mouth_visible': dialogue.get('mouth_visible'),
        'binding_status': dialogue.get('binding_status', 'unproven'),
        'windows': [[w['start_seconds'], w['end_seconds']] for w in dialogue.get('windows', [])],
    }
    return {'lip_review_scope': scope, 'lip_scope_id': pipeline._sha(pipeline._bytes(scope))}


def _normalize_lip_evidence(scope, roi, observations):
    """Validate and freeze exactly the evidence passed to the real measurement."""
    from .lip_sync_qc import _observations, _roi, HZ
    import math

    if roi is not None and observations is not None:
        raise pipeline.Blocked('一次只能选择固定嘴部区域或观察样本')
    if scope['mode'] != 'dialogue' and (roi is not None or observations is not None):
        raise pipeline.Blocked('此模式只允许人工审片，不适用单人对白的嘴部测量证据')
    wanted = scope['video']['sha256']
    if roi is not None:
        if not isinstance(roi, dict) or roi.get('video_sha256') != wanted:
            raise pipeline.Blocked('固定嘴部区域必须有此次视频候选的精确 video_sha256')
        coords = _roi({key: value for key, value in roi.items() if key != 'video_sha256'})
        roi = {**coords, 'approved': True, 'locked_framing': True, 'video_sha256': wanted}
    if observations is not None:
        audio = scope['audio']
        duration = min(30., audio['duration_seconds'])
        # Reuse the underlying temporal, confidence, exact-video and row bounds.
        _observations(observations, scope['video'], duration, math.floor(duration * HZ + 1e-8))
        observations = {'approved': True, 'video_sha256': wanted,
                        'samples': [[float(v) for v in row] for row in observations['samples']]}
    return roi, observations


def lip_qc(project_dir, sid, aid, *, roi=None, observations=None):
    from .lip_sync_qc import inspect_lip_sync

    root, _, plan, row, candidate = _approved_video(project_dir, sid, aid)
    review = _dialogue_review_scope(plan, row, candidate)
    receipt = pipeline._bytes(candidate)
    dialogue = row['dialogue']
    roi, observations = _normalize_lip_evidence(review['lip_review_scope'], roi, observations)
    measure_roi = {key: value for key, value in roi.items() if key != 'video_sha256'} if roi is not None else None
    audio = dialogue.get('audio')
    # The separately approved existing recording defines this analysis window.
    if not isinstance(audio, dict):
        result = {'status':'needs_review', 'basis':'authored-intent-human-review-only',
                  'reason':'无已批准的对白音轨；人工检查静音镜头的闭嘴意图'}
    else:
        result = inspect_lip_sync(root, candidate['artifact'], audio,
            speaker=dialogue.get('speaker'), mode=dialogue['mode'], roi=measure_roi, observations=observations,
            window={'video_start':0, 'audio_start':audio['offset_seconds'], 'duration':audio['duration_seconds'],
                    'speech_windows':review['lip_review_scope']['windows']})
    if result.get('status') == 'blocked':
        return result
    # Data can be revoked/replaced while the decoder runs: never return stale evidence.
    _, _, final_plan, final_row, current = _approved_video(root, sid, aid)
    if pipeline._bytes(current) != receipt or _dialogue_review_scope(final_plan, final_row, current) != review:
        raise pipeline.Blocked('口型检测期间审批、候选或对白区间已变化，请重新检查')
    # This proof names a particular measurement/report, not merely its materials.
    evidence = {'schema_version': 1, 'lip_scope_id': review['lip_scope_id'],
                'roi': roi, 'observations': observations,
                'report_sha256': pipeline._sha(pipeline._bytes(result))}
    return {**result, **review, 'lip_review_evidence': evidence,
            'lip_review_id': pipeline._sha(pipeline._bytes(evidence)), 'manual_review_required': True}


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


def _confirmed_lip_review(root, plan, row, candidate, lip_review_id, lip_review_evidence, confirm_lip_defect):
    settings = row['shot'].get('production')
    if not isinstance(settings, dict) or 'dialogue' not in settings:
        if lip_review_id is not None or lip_review_evidence is not None or confirm_lip_defect:
            raise pipeline.Blocked('该镜未声明 production.dialogue，不能登记严格口型复核')
        return None  # Preserve the existing approved-silent-material compositing CLI.
    if confirm_lip_defect is not True or lip_review_id is None or lip_review_evidence is None:
        raise pipeline.Blocked('须先运行 lip-qc 核对当前音画，并提供 --lip-review-id、--lip-review-evidence 与 --confirm-lip-defect')
    pipeline._id(lip_review_id, 64, 'lip_review_id')
    review = _dialogue_review_scope(plan, row, candidate)
    proof = lip_review_evidence
    if (not isinstance(proof, dict)
            or set(proof) != {'schema_version', 'lip_scope_id', 'roi', 'observations', 'report_sha256'}
            or type(proof['schema_version']) is not int or proof['schema_version'] != 1
            or proof['lip_scope_id'] != review['lip_scope_id']
            or pipeline._sha(pipeline._bytes(proof)) != lip_review_id):
        raise pipeline.Blocked('审查证据、ID 或当前候选、审批、音轨区间不一致，须重新复核')
    pipeline._id(proof['report_sha256'], 64, 'report_sha256')
    # Hashes alone are not evidence of execution. Re-run the actual read-only
    # measurement and require the entire canonical report/evidence identity.
    result = lip_qc(root, row['shot_id'], candidate['attempt_id'],
                    roi=proof['roi'], observations=proof['observations'])
    if (result.get('status') != 'needs_review' or result.get('lip_review_id') != lip_review_id
            or pipeline._bytes(result.get('lip_review_evidence')) != pipeline._bytes(proof)):
        raise pipeline.Blocked('实际口型审查报告无法复现，请重新质检和人工确认')
    return {**review, 'lip_review_id': lip_review_id, 'lip_review_evidence': result['lip_review_evidence'],
            'human_confirmed_defect': True}


def mouth_repair(project_dir, sid, aid, patch, mask, *, start_frame, end_frame, repair_id=None,
                 lip_review_id=None, lip_review_evidence=None, confirm_lip_defect=False):
    from .mouth_repair import plan_mouth_repair, apply_mouth_repair

    root, _, plan, row, candidate = _approved_video(project_dir, sid, aid)
    original_pid = plan['plan_id']
    original_receipt = pipeline._bytes(candidate)
    review = _confirmed_lip_review(root, plan, row, candidate, lip_review_id, lip_review_evidence, confirm_lip_defect)

    def validate_current():
        _, _, current, current_row, receipt = _approved_video(root, sid, aid)
        if current['plan_id'] != original_pid or pipeline._bytes(receipt) != original_receipt:
            raise pipeline.Blocked('口部修复期间审批计划或候选变化，停止发布')
        if review is not None and _dialogue_review_scope(current, current_row, receipt)['lip_scope_id'] != review['lip_scope_id']:
            raise pipeline.Blocked('口部修复期间对白证据发生变化，停止发布')
        return True

    if repair_id is None:
        if review is not None:
            validate_current()
        result = plan_mouth_repair(root, candidate, patch, mask, start_frame=start_frame, end_frame=end_frame,
                                   lip_review=review)
        if review is not None and result.get('status') == 'ready':
            validate_current()
        return result
    pipeline._id(repair_id, 64, 'repair_id')
    return apply_mouth_repair(root, candidate, patch, mask, start_frame=start_frame, end_frame=end_frame,
                              expected_repair_id=repair_id, validate_current=validate_current, lip_review=review)
