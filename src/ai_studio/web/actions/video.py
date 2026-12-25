"""Read-only reconstruction of eligible legacy video candidate inputs."""
from __future__ import annotations

import hashlib
from itertools import islice
import json
import math

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.cache import voice
from ai_studio.core.cache.render import file_signature, fingerprint, stable_seed, workflow_signature
from ai_studio.core.comfy import client as comfy
from ai_studio.core.comfy.h3_backend import select_h3_backend, select_mv_backend
from ai_studio.core.comfy.runner.mv_endpoints import mv_soundtrack, validate_mv_slots
from ai_studio.core.comfy.runner.video_plan import plan_shot
from ai_studio.core.prompts.h3 import pika_mv_audio_relations
from ai_studio.core.review import quality
from ai_studio.core.review.storyboard import _ordered_shots, prepare_formal_storyboard

from .boundary import checked_optional
from ai_studio.web.reads.paths import open_media_file, stream


_WORKFLOWS = {
    ('comic', 'pika_ref2va'): 'h3_pika_ref2va_api.json',
    ('comic', 'fl2va'): 'h3_api.json',
    ('mv', 'pika_ref2va'): 'h3_pika_ref2va_mv_api.json',
    ('mv', 'fl2va'): 'production_mv_fl2va_api.json',
    ('mv', 'i2va'): 'h3_api_mv.json',
}
_AUDIO = {'.wav', '.mp3', '.flac', '.m4a', '.aac', '.ogg', '.opus', '.aif', '.aiff'}


def _timings(root, shots):
    rel = 'output/镜头时长.json'
    try:
        state = storage.version(root, rel)
        values = json.loads(storage.bounded(root, rel, 1 << 20))
    except FileNotFoundError as exc:
        raise ValueError('缺少原生产线的实际镜长，请在原生产线重新规划后审核') from exc
    storage.fail(state[3] >= storage.version(root, 'project.json')[3],
                 '镜长早于本次工程修改，请重新运行原生产线的对轴并审核')
    storage.fail(isinstance(values, list) and len(values) == len(shots)
                 and all(type(v) in (int, float) and 0 < v <= 120 and math.isfinite(v) for v in values),
                 '实际镜长与当前镜头不匹配，请重新对轴')
    return list(map(float, values)), state


def _limited_input(root, rel):
    path = checked_optional(root, rel)
    size = storage.version(root, rel)[2]
    storage.fail(0 < size <= 512 << 20, '音轨或参考文件大小超出网页审核限制')
    return path


def _full_sha(root, path):
    rel = path.relative_to(root).as_posix()
    state = storage.version(root, rel)
    _limited_input(root, rel)
    h = hashlib.sha256()
    with stream(root, rel, limit=512 << 20) as (handle, _):
        for block in iter(lambda: handle.read(1 << 20), b''):
            h.update(block)
    storage.fail(storage.version(root, rel) == state, '音轨内容已变化，请重新审核')
    return h.hexdigest()


def _audio(root, project, kind, mode):
    if kind == 'mv' and mode == 'fl2va':
        track = mv_soundtrack(project, root)
        if track is not None:
            # Re-check the authored path itself, not the core's resolved path.
            checked_optional(root, storage.relative(project['music']['source_file']))
        return None, _full_sha(root, track) if track is not None else ''
    if kind != 'mv' or mode != 'pika_ref2va':
        return None, ''
    songs = sorted(islice((root / 'output').glob('song.*'), 33))
    storage.fail(len(songs) <= 32, 'MV 音轨选择不明确，请在原生产线审核')
    if not songs:
        return None, ''
    lyrics = (project.get('music') or {}).get('lyrics') or ''
    storage.fail(isinstance(lyrics, str) and not any(
        line.strip() and not line.strip().startswith(('[', '(', '（')) for line in lyrics.splitlines()),
        '旧 Pika 歌词 MV 无法复验 ASR 裁切来源，请在原生产线查看并审批')
    storage.fail(songs[0].suffix.lower() in _AUDIO, 'MV 当前音轨格式未知，请在原生产线审核')
    return _limited_input(root, songs[0].relative_to(root).as_posix()), ''


def verify_video(store, project, shot, row, verify_still, selected):
    params = row.get('params')
    storage.fail(isinstance(params, dict), '视频候选缺少原渲染证据')
    sid, root = shot['shot_id'], store.root
    opening = selected(store, 'image', sid)
    storage.fail(opening is not None, '视频依赖的已选首帧已失效')
    verify_still(store, project, shot, opening)
    _limited_input(root, f'keyframes/{sid:03d}.png')
    kinds = (['mv'] if project.get('mv_frame_mode') == 'fl2va' or project.get('production_kind') == 'mv'
             else ['comic', 'mv'] if project.get('production_kind') not in ('comic', 'animation')
             else ['comic'])
    supported = []
    for kind in kinds:
        choice = select_mv_backend if kind == 'mv' else select_h3_backend
        _, mode = choice(project, comfy.CFG)
        path = comfy.BASE_DIR / 'workflows' / 'video' / _WORKFLOWS[kind, mode]
        wf_sig = workflow_signature(path)
        if mode == params.get('mode') and wf_sig and wf_sig == params.get('workflow'):
            supported.append((kind, mode, wf_sig))
    storage.fail(len(supported) == 1, '当前视频配方与候选不符或无法唯一确认，请回原生产线审核')
    kind, mode, wf_sig = supported[0]
    if mode == 'fl2va':
        tail = selected(store, 'tail', sid)
        storage.fail(tail is not None, '视频依赖的已选尾帧已失效')
        verify_still(store, project, shot, tail)
        _limited_input(root, f'keyframes/{sid:03d}_end.png')
    shots = _ordered_shots(project)
    durations, timing_state = _timings(root, shots)
    idx = next(i for i, item in enumerate(shots) if item['shot_id'] == sid)
    if kind == 'mv' and mode == 'fl2va':
        validate_mv_slots(durations, comfy.FPS)
    if (project.get('quality') or {}).get('storyboard_review'):
        snapshot = prepare_formal_storyboard(project, root, durations)
        approval = 'output/review/quality/storyboard.json'
        pending = 'output/review/quality/storyboard-preview.json'
        storage.fail(all(json.loads(storage.bounded(root, marker, 16 << 10)) == snapshot.record
                         for marker in (approval, pending)), '当前正式分镜尚未批准')
        snapshot.verify()

    anchor = str(project.get('character_anchor') or '').strip()
    ref = project.get('character_ref_image') or ('character_ref.png' if anchor else None)
    identity, identity_sig = None, ''
    if ref:
        identity = checked_optional(root, storage.relative(ref))
        if identity.is_file() and mode == 'pika_ref2va' and project.get('pika_use_identity_reference'):
            checked_optional(root, 'output/review/quality/anchor/approved-reference.json')
            _limited_input(root, identity.relative_to(root).as_posix())
            identity_sig = file_signature(identity)
    if not (kind == 'mv' and mode == 'fl2va') and project.get('tts_enabled', True) and str(shot.get('narration') or '').strip():
        folder = root / 'output' / 'tts'
        for file in [voice._record_path(folder, sid), *(folder / f'voice_{sid:03d}{ext}' for ext in voice._EXTENSIONS)]:
            rel = file.relative_to(root).as_posix()
            if checked_optional(root, rel).is_file():
                _limited_input(root, rel)
    audio, soundtrack = _audio(root, project, kind, mode)
    relations = pika_mv_audio_relations(shots, durations, comfy.FPS) if kind == 'mv' and mode == 'pika_ref2va' else {}
    offset = 0.0
    for duration in durations[:idx]:
        offset += duration  # Match quality video producer: no compensated summation.
    plan = plan_shot(
        shot, project=project, dur=durations[idx], video_mode=mode,
        keyframes_dir=root / 'keyframes', out_dir=root / 'output', quality_store=store,
        character_anchor=anchor, character_ref_path=identity, identity_image_sig=identity_sig,
        wf_sig=wf_sig, refine_sig=fingerprint(json.dumps(comfy.REFINE_CFG, sort_keys=True, ensure_ascii=False)),
        reference_audio_path=audio, reference_audio_relation=relations, shot_audio_offset=offset,
        mv_soundtrack_signature=soundtrack, quiet=True,
    )
    base_seed = (shot.get('quality_seeds') or {}).get('video')
    base_seed = quality._valid_seed(base_seed) if base_seed is not None else stable_seed('quality-video', sid)
    storage.fail(quality.context_id(plan.fingerprint, base_seed) == row['context']
                 and storage.encoded(plan.quality) == storage.encoded(params)
                 and storage.version(root, 'output/镜头时长.json') == timing_state,
                 '视频的实际镜长、画面、音轨或配方与当前输入不符，请重新审核')
    rel = row['path'].relative_to(root).as_posix()
    with open_media_file(root, rel, set()) as (handle, _info):
        digest = hashlib.sha256()
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
        storage.fail(digest.hexdigest() == row['sha256'], '视频候选 SHA-256 已变化')
    return base_seed
