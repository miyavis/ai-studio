"""Generate the human review page and persist or verify its approval."""
from __future__ import annotations

import base64
import html
import io
import json

from PIL import Image

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.project import decision as delegation
from .evidence import Blocked, _bytes, _id, _new, _path, _sha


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
    if 'drama_review' in plan:
        page.append('<h2>表演与接戏</h2><p>仅核对作者声明与参考图，不自动判断视频中的面孔和表演。</p>')
        for item in plan['drama_review']['findings']:
            page.append('<p>镜 ' + esc(item['shot_id']) + ' · ' + esc(item['message']) + '</p>')
    if 'continuity_review' in plan:
        page.append('<h2>跨镜连续性审核</h2><p>锁定已审参考输入和作者记录的镜头状态，不代表自动识别成片角色或服装。</p><pre>'
                    + esc(json.dumps(plan['continuity_review'], ensure_ascii=False, sort_keys=True, indent=2)) + '</pre>')
    if plan.get("video_carry_forward"):
        page.append('<h2>Explicit original Pika candidates to carry forward</h2><p>Only these exact historical candidates may be adopted; this is not final video selection approval.</p><pre>'
                    + esc(json.dumps(plan["video_carry_forward"],ensure_ascii=False,sort_keys=True,indent=2)) + '</pre>')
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


def review_binding(root, plan_id):
    """Return the exact already-frozen review evidence for an Agent to observe."""
    folder = f"output/production/reviews/{_id(plan_id, 64, 'plan_id')}"
    root = storage.root_path(root)
    raw = storage.bounded(root, folder + "/plan.json", 16 << 20)
    plan = json.loads(raw)
    if (plan.get("plan_id") != plan_id or plan.get("status") != "ready" or _bytes(plan) != raw
            or _sha(_bytes({k: v for k, v in plan.items() if k != "plan_id"})) != plan_id):
        raise Blocked("冻结计划证据已改变")
    page = storage.bounded(root, folder + "/index.html", 64 << 20)
    return {"plan_id": plan_id, "plan_sha256": _sha(raw), "page_sha256": _sha(page)}


def _review(root, plan, mode, *, decision_ref=None):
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
    binding = {'plan_id': pid, 'page_sha256': _sha(page), 'plan_sha256': _sha(data)}
    human = 'explicit-human-approval'
    if mode == 'approve':
        fields = delegation.approval_fields(root, binding, "approve_plan", human, decision_ref)
        record = _bytes(binding | fields)
        if decision_ref is None:
            _new(approval, record)
        else:
            def guard():
                delegation.verify_decision(root, decision_ref, action="approve_plan",
                                           binding=binding, for_apply=True)
                if manifest.read_bytes() != data or index.read_bytes() != page:
                    raise Blocked("审核页或清单已发生变化")
            storage.publish(root, directory + '/approval.json', record, guard=guard)
    elif mode == 'check':
        try:
            raw = storage.bounded(root, directory + '/approval.json', 4096)
            row = json.loads(raw)
            fields = delegation.check_approval_fields(root, row, binding, "approve_plan", human)
            if raw != _bytes(binding | fields):
                raise Blocked('尚未明确批准本计划')
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            raise Blocked('尚未明确批准本计划') from exc
    return {'status': 'approved' if mode == 'approve' else 'review', 'plan_id': pid,
            'path': index.relative_to(root).as_posix()}
