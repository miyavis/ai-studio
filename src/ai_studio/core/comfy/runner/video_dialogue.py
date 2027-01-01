"""Build an opt-in, reviewable single-shot Ref2VA packet. Never queue a job."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import hashlib
import io
import json
import os
from pathlib import Path
from ai_studio.paths import REPO_ROOT
import shutil
import tempfile
import wave

from PIL import Image, ImageOps

from ai_studio.core.asset_tasks.gate import _regular, _safe_image_path, load_project, require_legacy_asset_tasks_safe
from ai_studio.core.media.publication import publish_tree
from ai_studio.core.comfy.h3_grid import H3_MAX_FRAMES, director_render_frames, snap_h3_frames
from ai_studio.core.director.dialogue import _AUDIO_FORMATS, plan_dialogue
from .video_graph import _pika_ref_item, _pika_audio_item

_TEMPLATE = REPO_ROOT/'workflows/video/h3_pika_ref2va_api.json'
_TEMPLATE_SHA = '4d89927942217d9ae869a941345416ed2f163f7b5e55b31889231e953fa01f2c'
_LANDSCAPE = _TEMPLATE.with_name('h3_pika_ref2va_mv_api.json')
_LANDSCAPE_SHA = '9ee239334dca38315c05a64a56499e16fbe16cd2dffa3d0e56c002c600b25491'
_LANDSCAPE_LOWVRAM = _TEMPLATE.with_name('h3_pika_ref2va_mv_lowvram8_api.json')
_LANDSCAPE_LOWVRAM_SHA = '3a907abefef95b1268959c68595d8f349cc71af5d85e4b79731d5810b37111d9'
_PORTRAIT_LOWVRAM = _TEMPLATE.with_name('h3_pika_ref2va_comic_portrait_lowvram8_api.json')
_PORTRAIT_LOWVRAM_SHA = '47e1af1c4b0397252af7bb667a15984f26ffa24ee195f15562699b01ac94b74b'
FPS = 24
DIRECTOR_AUDIO_FORMATS = frozenset(_AUDIO_FORMATS)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _read(path, cap):
    _regular(path)
    with path.open('rb') as src:
        raw = src.read(cap+1)
    _require(0 < len(raw) <= cap, '空文件或超出读取限制')
    return raw


def _directory(root, relative, *, create=False):
    """Constrain existing paths and reject symlinks/junctions even inside root."""
    cursor = root
    for component in Path(relative).parts:
        _require(component not in ('.','..') and not Path(component).anchor, '非法目录')
        cursor = cursor/component
        if create: cursor.mkdir(exist_ok=True)
        _regular(cursor, directory=True)
        _require(cursor.resolve(strict=True)==cursor,'目录包含别名')
    return cursor


def _sample(value, rate):
    n = Decimal(str(value))*rate
    _require(n == n.to_integral_value(), '批准区间必须落在原录音的完整样本边界，不进行重采样')
    return int(n)


def _excerpt(data, audio):
    """Select existing PCM samples, unchanged in format, including all pauses."""
    try:
        with wave.open(io.BytesIO(data),'rb') as src:
            ch, width, rate, n, compression, _ = src.getparams()
            _require(compression=='NONE' and ch in (1,2) and width in (1,2,3,4)
                     and 8000 <= rate <= 192000, '仅支持单/双声道 8–192 kHz PCM WAV')
            first = _sample(audio['offset_seconds'],rate)
            count = _sample(audio['duration_seconds'],rate)
            _require(0 < count and first+count <= n, '批准区间超出源样本')
            src.setpos(first)
            frames = src.readframes(count)
            _require(len(frames)==count*width*ch, '录音样本不完整，不能补造')
            result = io.BytesIO()
            with wave.open(result,'wb') as dst:
                dst.setparams((ch,width,rate,0,'NONE','not compressed'))
                dst.writeframes(frames)
    except (wave.Error, EOFError, OSError) as exc:
        raise ValueError('需要可读的 PCM WAV 原始音轨') from exc
    return result.getvalue(), {'sample_rate':rate,'channels':ch,'sample_width':width,
                               'start_sample':first,'samples':count,'pcm_sha256':_hash(frames)}


def _director_excerpt(root, audio):
    """Deterministically decode the approved source to one bounded Pika guide."""
    from ai_studio.core.asset_tasks.ledger import storage
    from ai_studio.core.media.utils import run_ffmpeg
    from subprocess import SubprocessError

    path = storage.checked(root, audio["path"])
    data = storage.bounded(root, audio["path"], 256 << 20)
    _require(_hash(data) == audio["sha256"], "批准音轨已变化")
    demuxer = _AUDIO_FORMATS[path.suffix.lower()]
    rate = 48000
    def sample(value):
        return int((Decimal(str(value)) * rate).to_integral_value(rounding=ROUND_HALF_UP))
    start = sample(audio["offset_seconds"])
    count = sample(audio["duration_seconds"])
    _require(0 < count <= 15 * rate, "口型参考音频超出镜头窗口")
    with tempfile.TemporaryDirectory(prefix="director-audio-guide-") as folder:
        src = Path(folder) / ("source" + path.suffix)
        clip = Path(folder) / "reference.wav"
        src.write_bytes(data)
        args = ["-v", "error", "-nostdin", "-n", "-protocol_whitelist", "file", "-f", demuxer]
        if demuxer == "mov":
            args += ["-enable_drefs", "0"]
        try:
            run_ffmpeg([*args, "-i", src, "-map", "0:a:0", "-vn", "-sn", "-dn",
                        "-af", f"aresample={rate},atrim=start_sample={start}:end_sample={start+count},asetpts=PTS-STARTPTS",
                        "-ac", "2", "-c:a", "pcm_s16le", "-map_metadata", "-1", clip], timeout=60)
        except SubprocessError as exc:
            raise ValueError("无法解码已批准歌曲/对白的本镜参考区间") from exc
        payload = _read(clip, 4 << 20)
    with wave.open(io.BytesIO(payload), "rb") as decoded:
        _require(decoded.getnframes() == count and decoded.getframerate() == rate
                 and decoded.getnchannels() == 2 and decoded.getsampwidth() == 2,
                 "参考音源不足窗口长度，不会合成补齐")
        pcm = decoded.readframes(count)
    _require(_hash(storage.bounded(root, audio["path"], 256 << 20)) == audio["sha256"],
             "生成参考片段期间原音轨已变化")
    return payload, {"sample_rate": rate, "channels": 2, "sample_width": 2, "start_sample": start,
                     "samples": count, "pcm_sha256": _hash(pcm)}


def portrait_opening(image, source, size):
    """Derive a bounded silent-video reference, keeping the approved source intact."""
    _require(_hash(image) == source["sha256"] and size == [480, 864],
             "portrait opening must bind the exact frozen source and approved video size")
    with Image.open(io.BytesIO(image)) as im:
        width, height = im.size
        _require(im.format == "PNG" and not getattr(im, "is_animated", False)
                 and (width, height) == (source["width"], source["height"])
                 and 480 <= width < height <= 1536 and height >= 864
                 and abs(width / height - 480 / 864) <= 0.015,
                 "portrait resize only permits a minimal center crop of an equivalent vertical opening")
        out = io.BytesIO()
        resized = ImageOps.fit(im.convert("RGB"), (480, 864), Image.Resampling.LANCZOS)
        resized.save(out, format="PNG", compress_level=1)
        derived = out.getvalue()
    return derived, {"algorithm": "lanczos-center-fit-rgb-png-v1",
                     "source_sha256": source["sha256"], "source_size": [width, height],
                     "width": 480, "height": 864, "opening_sha256": _hash(derived)}


def _graph(plan, ident, image_name, audio_name, motion):
    if plan['template_sha256']==_PORTRAIT_LOWVRAM_SHA:
        _require('director' in plan and [plan['width'],plan['height']]==[480,864]
                 and plan['mode'] in ('none','voiceover'),
                 'portrait lowvram-8 requires an approved silent/voiceover MV or comic reference')
        template=_PORTRAIT_LOWVRAM
    elif plan['template_sha256']==_LANDSCAPE_LOWVRAM_SHA:
        _require('director' in plan and plan['width']>plan['height'], 'lowvram-8 requires an approved landscape director video')
        template=_LANDSCAPE_LOWVRAM
    else:
        template=_LANDSCAPE if plan['width']>plan['height'] else _TEMPLATE
    graph=json.loads(_read(template,2<<20))
    _require(_hash(_json(graph))==plan['template_sha256'],'Pika 模板与已审查绑定结构不匹配')
    d=graph['12']['inputs']
    d.update(width=plan['width'],height=plan['height'])
    task=d['task_type']; mode=plan['mode']; duration=round(plan['render_frames']/FPS,6)
    direction = plan['direction']
    if mode=='voiceover':
        direction = 'Off-screen narration is mixed later. No person mouths words in this shot.'
    prompt=motion+'\n'+direction
    if mode in ('dialogue','singing'):
        windows=', '.join(f"{w['start_seconds']:g}–{w['end_seconds']:g}" for w in plan['windows'])
        prompt+=' The authored active mouth windows in shot-local seconds are '+windows+'. Preserve rests.'
    refs=[_pika_ref_item(image_name)]
    voices=[_pika_audio_item(audio_name)] if mode in ('dialogue','singing') else []
    segment={'id':'sh_%03d'%plan['shot_id'],'start':0,'length':plan['render_frames'],
             'frameCount':plan['render_frames'],'durationSec':duration,'prompt':prompt,
             'taskType':task,'refs':refs,'refAudios':voices,'refVideos':[],
             'startImage':None,'endImage':None,'genImage':{'imageFile':'','fileName':''},
             'negativePrompt':'','refImageSize':'1280','audioOverride':False,'loras':[],
             'continuityFromPrev':False}
    d['timeline_data']=json.dumps({
        'version':5,'editMode':'segment','timelineMode':'prompt_batch',
        'width':d['width'],'height':d['height'],'refMaxSize':d['ref_max_size'],
        'frameRate':FPS,'totalFrames':plan['render_frames'],'durationSec':duration,
        'global':{'taskType':task,'commonEnabled':False,'prompt':'','refs':[],'refAudios':[],'refVideos':[]},
        'output':{'audioMode':'mute','mode':'fixed','width':d['width'],'height':d['height'],'multiple':32},'segments':[segment],'shots':[],'videoClips':[],'keyframes':[],
        'batchWorkspaces':{'r2v':{'editMode':'segment','selectedIndex':0,'segments':[segment],
                                 'runSelection':[],'globalCommon':{'commonEnabled':False,'refs':[],
                                                                  'refAudios':[],'refVideos':[],'prompt':''}}},
        'runSelectEnabled':False,'runSelection':[],'liveTaePreview':False
    },ensure_ascii=False)
    d.update(seed=plan.get('pika_recipe_override',{}).get('seed',int(ident[:12],16)),total_frames=plan['render_frames'],frame_rate=float(FPS) if plan['template_sha256']==_PORTRAIT_LOWVRAM_SHA else FPS,global_prompt='')
    if "director" in plan:
        d["cache_name"] = "director_" + ident[:24]
    # Keep the model's reference-conditioning components, not its audio output.
    graph['6']['inputs'].pop('audio')
    graph.pop('8')  # no extra sink / preview
    graph['7']['inputs']['filename_prefix']='dialogue_take/'+ident[:24]
    _require(graph['6']['inputs']['images']==['12',0] and graph['7']['inputs']['video']==['6',0]
             and not any(v==['12',1] for node in graph.values() for v in node['inputs'].values()),
             '不能证明静音输出链')
    return graph


def _build(root, sid):
    root,project,raw=load_project(root)
    _require(type(sid) is int and sid>0,'镜号必须是正整数')
    from ai_studio.core.production.director_phase import settings
    director = settings(project)
    editor = None
    if director is None:
        require_legacy_asset_tasks_safe(project)
    else:
        from ai_studio.core.production import pipeline as formal
        _require(director["phase"] == "video", "先完成首帧选择并批准导演视频计划")
        # Build a fresh complete plan; reuse asset evidence only within this call.
        _, current, plan = formal._context(root, _reuse_asset_snapshot=True)
        _require(current == project and _hash(raw) == plan["project_sha256"], "项目在口型规划期间发生变化")
        formal._match(plan, plan["plan_id"])
        formal._review(root, plan, "check")
        _require(str(sid) not in plan.get("video_carry_forward", {}), "carried video must be adopted from its approved original attempt, not rendered")
        route = formal._select(plan, sid)["route"]
        _require(route.get("render_mode") == "pika-dialogue-take", "本镜没有获批准的严格音轨口型路线")
        editor = _editor(plan, route)
    return _build_packet(root, project, _hash(raw), sid, editor, route if editor else None)


def _editor(plan, route):
    return {"production_plan_id": plan["plan_id"], "route_id": route["route_id"],
            "frames_id": route["director_source"]["frames_id"],
            "source": route["director_source"], "timing": route["timing"]}


def _build_packet(root, project, project_sha256, sid, editor, route):
    """Build exact recipe from caller-verified authored data and frozen route.

    Historical callers must prove original plan/row equality and both approvals;
    this pure helper is never itself a dispatch or approval boundary.
    """
    shots=project.get('shots')
    _require(isinstance(shots,list) and all(isinstance(s,dict) and type(s.get('shot_id')) is int for s in shots),
             '无效的镜头列表')
    ids=[s['shot_id'] for s in shots]
    _require(len(set(ids))==len(ids) and sid in ids,'重复或不存在的镜号')
    shot=shots[ids.index(sid)]
    chosen = project.get('h3_backend')
    from ai_studio.core.comfy.h3_backend import select_h3_backend
    _require((chosen is None or select_h3_backend(project)[0] == 'pika_h3_ref2va') and not project.get('mv_frame_mode'),
             '严格素材包仅支持 Pika Ref2VA，不静默替换原生或首尾帧路线')
    prod=shot.get('production') or {}
    _require(isinstance(prod,dict) and (editor is not None or 'dialogue' in prod), '镜头未显式配置 production.dialogue')
    from ai_studio.core.review.quality import enabled
    # Quality-enabled pipelines must retain their own approval/promotion chain.
    _require(editor is not None or not enabled(project),'独立素材包不旁路已有审核链；已启用 quality 的项目尚不支持')
    design=plan_dialogue(project,shot,root)
    if design is None and editor is not None:
        design = {"status":"ready", "mode":"none", "speaker":None, "windows":[], "prompt_direction":"", "audio":None}
    _require(design and design['status']!='blocked','对白计划无法核验：'+str((design or {}).get('findings')))
    source=design['audio']; clip=None; selection=None
    if editor is not None and design["mode"] == "voiceover":
        source = None  # Voiceover joins the final mix, not the mouth reference.
    if source:
        if editor is not None:
            clip, selection = _director_excerpt(root, source)
        else:
            _require(Path(source['path']).suffix.lower()=='.wav','严格裁切仅支持已批准 PCM WAV，不自动改换音轨')
            src=root/_safe_image_path(root,source['path'])
            data=_read(src,256<<20)
            _require(_hash(data)==source['sha256'],'批准音轨已变化')
            clip,selection=_excerpt(data,source)
    duration=Decimal(str(shot.get('duration')))
    frames=Decimal(editor['timing']['frames']) if editor is not None else duration*FPS
    _require(frames==frames.to_integral_value() and 2<=frames<=H3_MAX_FRAMES,
             '镜头时长须落在 24 fps 的整帧，且在 H3 机位上限内')
    rendered=director_render_frames(int(frames)) if editor is not None else snap_h3_frames(int(frames))
    _require(editor is None or rendered == route['render_frames'], '渲染帧数与批准的导演路线不一致')
    _require(rendered<=H3_MAX_FRAMES,'该长度不能在 H3 帧格内完整渲染')
    image_rel = editor['source']['path'] if editor is not None else 'keyframes/%03d.png'%sid
    image_path=root/_safe_image_path(root,image_rel)
    image=_read(image_path,32<<20)
    if editor is not None:
        _require(_hash(image) == editor["source"]["sha256"], "正式首帧已被替换")
    resize = route.get("pika_opening_resize") if editor is not None else None
    if resize is not None:
        _require(design["mode"] in ("none", "voiceover") and shot.get("lip_sync") is not True,
                 "portrait resize is restricted to silent/voiceover shots, not mouth-guided takes")
        image, actual = portrait_opening(image, editor["source"], [resize["width"], resize["height"]])
        _require(actual == resize, "derived opening does not match the approved route")
    with Image.open(io.BytesIO(image)) as im:
        _require(im.format=='PNG' and not getattr(im,'is_animated',False) and max(im.size)<=8192,
                 '开场帧不是有效单帧 PNG')
        width,height=im.size
        _require(min(width,height)>=256 and max(width,height)<=1536 and width*height<=1100000
                 and width%32==height%32==0,'开场帧须为每边 256–1536、32 倍数且不超过 110 万像素；不会改变画幅')
        im.verify()
    override = route.get("pika_recipe_override", {}) if editor is not None else {}
    motion=override.get("motion",shot.get('h3_motion_prompt'))
    if editor is not None and project["production"].get("kind") in ("comic", "mv"):
        from ai_studio.core.director.drama import motion_prompt
        motion = motion_prompt(shot, motion, timing=editor["timing"])
    _require(isinstance(motion,str) and 0<len(motion.strip())<=8192,'镜头缺少有效画面表演提示')
    context={'protocol':'pika-dialogue-take/1','shot_id':sid,'project_sha256':project_sha256,
             'template_sha256':route['workflow_sha256'] if editor is not None else (_LANDSCAPE_SHA if width>height else _TEMPLATE_SHA),
             'width':width,'height':height,'opening_sha256':_hash(image),'fps':FPS,
             'shot_frames':int(frames),'render_frames':rendered,'mode':design['mode'],
             'speaker':design['speaker'],'windows':design['windows'],'direction':design['prompt_direction'],
             'audio':source,'clip_sha256':_hash(clip) if clip else None,'pcm_selection':selection}
    if editor is not None:
        context["director"] = editor
        if override:
            context["pika_recipe_override"] = override
    image_name='opening_'+context['opening_sha256']+'.png'
    audio_name='take_'+context['clip_sha256']+'.wav' if clip else None
    recipe=_hash(_json(_graph(context,'0'*64,image_name,audio_name,motion)))
    ident=_hash(_json({'context':context,'graph_recipe_sha256':recipe}))
    graph=_json(_graph(context,ident,image_name,audio_name,motion))
    plan={**context,'plan_id':ident,'graph_sha256':_hash(graph),
          'mouth_audio_input':audio_name if design['mode'] in ('dialogue','singing') else None,
          'finish_audio_input':audio_name,
          'status':'graph_prepared_not_rendered','approval':'manual_visual_review_required'}
    files={'input/'+image_name:image,'graph_api.json':graph}
    if clip: files['input/'+audio_name]=clip
    return root,plan,files


def plan_take(root, sid):
    return _build(root,sid)[1]


def _current(root,sid,ident):
    _require(plan_take(root,sid)['plan_id']==ident,'批准、素材或时间区间已变化；请重新 plan')


def _packet(root, sid, ident):
    root,plan,files=_build(root,sid)
    return _packet_from_build(root,plan,files,ident)


def _packet_from_build(root, plan, files, ident):
    sid=plan['shot_id']
    _require(plan['plan_id']==ident,'计划 ID 过期或不匹配')
    base=f'output/dialogue_takes/{sid:03d}/{ident}'
    manifest={**plan,'bundle':base}
    return root,base,manifest,{**files,'manifest.json':_json(manifest)}


def _verify_files(base, files):
    for name,data in files.items():
        file=base/_safe_image_path(base,name)
        _require(_read(file,len(data))==data,'已存在的素材包文件被修改：'+name)


def prepare_take(root, sid, ident):
    return _prepare_packet(*_packet(root,sid,ident))


def _prepare_packet(root, relative, manifest, files):
    # Internal callers may use the immediately built packet. Both fresh
    # _current checks below still rebuild the approved content independently.
    sid,ident=manifest['shot_id'],manifest['plan_id']
    parent=_directory(root,Path(relative).parent,create=True)
    dst=parent/ident
    if not dst.exists():
        staging=Path(tempfile.mkdtemp(prefix='.prepare-',dir=parent))
        try:
            (staging/'input').mkdir()
            for name,data in files.items(): (staging/name).write_bytes(data)
            def guard():
                _current(root,sid,ident)
                _directory(root,Path(relative).parent)
            try: publish_tree(staging, dst, guard=guard)
            except OSError:
                if not dst.is_dir(): raise
        finally:
            if staging.exists(): shutil.rmtree(staging)
    _directory(root,relative)
    _verify_files(dst,files); _current(root,sid,ident)
    return manifest


def verified_packet(root, sid, ident):
    root,relative,manifest,files=_packet(root,sid,ident)
    base=_directory(root,relative)
    _verify_files(base,files)
    return root,base,manifest,files


def bound_inputs(manifest,files):
    names=['opening_'+manifest['opening_sha256']+'.png']
    if manifest['mouth_audio_input']: names.append(manifest['mouth_audio_input'])
    return {name:files['input/'+name] for name in names}


def stage_evidence(root,base,manifest,files,endpoint,target, *, graph=None):
    data={'endpoint':endpoint,'input_dir':str(target),'plan_id':manifest['plan_id'],
          'graph_sha256':manifest['graph_sha256'],
          'inputs':{k:_hash(v) for k,v in bound_inputs(manifest,files).items()}}
    if graph is not None:
        data["execution_graph_sha256"] = _hash(graph)
    return (base/'staging'/(_hash(_json(data))+'.json')), _json(data)


def director_execution_graph(files, *, capabilities=None):
    """Only the exact normalized SaveVideo layout advertised by the local server."""
    from ai_studio.core.comfy import client
    from ai_studio.core.production.director_video import live_checks
    graph = json.loads(files["graph_api.json"])
    caps = client.object_info() if capabilities is None else capabilities
    fields = graph["7"]["inputs"]
    save = caps.get("SaveVideo", {}).get("input", {}).get("required", {})
    selector = save.get("format", [])
    if selector and selector[0] == "COMFY_DYNAMICCOMBO_V3":
        fields.pop("codec", None)
    else:
        fields.pop("format.codec", None)
    director = graph["12"]["inputs"]
    server = caps.get("MiniMaxH3Director", {}).get("input", {})
    required, optional = server.get("required", {}), server.get("optional", {})
    ports = required | optional
    # The original UI's exported panel state stores stale tokens in these
    # optional performance controls. Normalize only these known panel fields;
    # actual models, task, durations and clip links must match verbatim.
    for name in ("clear_vram_between_segments", "clear_vram_before_refine",
                 "clear_vram_before_face_refine", "clear_vram_before_decode"):
        port = ports.get(name)
        if port and port[0] == "BOOLEAN":
            director[name] = bool(port[1].get("default", False)) if len(port) > 1 else False
        elif port is None:
            director.pop(name, None)
    for name in ("bd_grp_sample", "bd_grp_advanced", "bd_grp_perf", "minimax_director_ui"):
        port = ports.get(name)
        if port and port[0] == "BDGROUP":
            director[name] = port[1]["default"]
        elif name not in required and (not port or port[0] != "STRING"):
            director.pop(name, None)
    live_checks(caps, graph)
    return _json(graph)


def _dir_identity(path):
    info=_regular(path,directory=True)
    return (info.st_dev,info.st_ino)


def _staged_file_identity(root, path, data):
    # Read exact bytes and reject link/redirection/identity races. This never
    # republishes an input or evidence file, including a missing one.
    rel=path.relative_to(root).as_posix()
    def version():
        info=_regular(root/_safe_image_path(root,rel))
        _require(info.st_nlink==1,"staged file must be a single-link regular file")
        return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    before=version()
    _require(_read(path,len(data))==data and version()==before,"staged file changed")
    return before


def _stage_identity(root,target,stamp,raw,graph_path,execution,manifest,files):
    target_id=_dir_identity(target)
    proof={"target":target_id,"stamp":_staged_file_identity(root,stamp,raw),
           "graph":_staged_file_identity(root,graph_path,execution),
           "inputs":{name:_staged_file_identity(target,target/name,data)
                     for name,data in bound_inputs(manifest,files).items()}}
    _require(_dir_identity(target)==target_id,"staged input directory changed")
    return proof


def stage_take(root,sid,ident,*,capabilities=None,_capture_identity=False):
    """Copy only approved content-addressed inputs to a uniquely identified local server."""
    from ai_studio.core.comfy import client
    from ai_studio.core.comfy.environment import loopback
    root,base,manifest,files=verified_packet(root,sid,ident)
    endpoint=client.endpoint()
    _require(loopback(endpoint),'仅可准备已选定的本机实例')
    target=client.input_dir().resolve(strict=True); target_id=_dir_identity(target)
    execution = director_execution_graph(files, capabilities=capabilities) if "director" in manifest else None
    for name,data in bound_inputs(manifest,files).items():
        dst=target/name
        if not dst.exists():
            with tempfile.NamedTemporaryFile(dir=target,delete=False) as temp:
                tmp=Path(temp.name)
                try: temp.write(data)
                except BaseException:
                    temp.close(); tmp.unlink(missing_ok=True); raise
            try:
                _current(root,sid,ident)
                try: os.link(tmp,dst)
                except FileExistsError: pass
            finally: tmp.unlink(missing_ok=True)
        _require(_read(dst,len(data))==data,'实例输入目录存在同名不同内容，不覆盖')
    _current(root,sid,ident)
    _require(client.endpoint()==endpoint and client.input_dir().resolve(strict=True)==target,'目标实例或路径已变化')
    stamp,raw=stage_evidence(root,base,manifest,files,endpoint,target,graph=execution)
    _directory(root,stamp.parent.relative_to(root),create=True)
    graph_path = base / 'graph_api.json'
    if execution is not None:
        from ai_studio.core.asset_tasks.ledger import storage
        graph_path = stamp.with_suffix(".graph_api.json")
        storage.publish(root, graph_path.relative_to(root).as_posix(), execution,
                        guard=lambda: _current(root,sid,ident))
    for name,data in bound_inputs(manifest,files).items():
        _require(_read(target/_safe_image_path(target,name),len(data))==data,'实例输入发生变化')
    with tempfile.NamedTemporaryFile(dir=stamp.parent,delete=False) as handle:
        handle.write(raw); tmp_stamp=Path(handle.name)
    try:
        try: os.link(tmp_stamp,stamp)
        except FileExistsError: _require(_read(stamp,len(raw))==raw,'既有 stage 凭证被修改')
    finally: tmp_stamp.unlink(missing_ok=True)
    result={'status':'inputs_staged_not_submitted','graph_sha256':_hash(execution) if execution is not None else manifest['graph_sha256'],
            'graph':str(graph_path),'input_dir':str(target),'plan_id':ident}
    if _capture_identity:
        _require(execution is not None and _dir_identity(target)==target_id,"staged director input directory changed")
        result["_identity"]=_stage_identity(root,target,stamp,raw,graph_path,execution,manifest,files)
    return result


def _verify_staged_take(root,sid,ident,staged,*,capabilities):
    """Freshly verify the exact existing director stage; never fix missing proof."""
    from ai_studio.core.comfy import client
    from ai_studio.core.comfy.environment import loopback
    root,base,manifest,files=verified_packet(root,sid,ident)
    endpoint=client.endpoint()
    _require(loopback(endpoint),"staged endpoint must remain local")
    target=client.input_dir().resolve(strict=True);_regular(target,directory=True)
    execution=director_execution_graph(files,capabilities=capabilities)
    stamp,raw=stage_evidence(root,base,manifest,files,endpoint,target,graph=execution)
    graph_path=stamp.with_suffix(".graph_api.json")
    result={"status":"inputs_staged_not_submitted","graph_sha256":_hash(execution),
            "graph":str(graph_path),"input_dir":str(target),"plan_id":ident,
            "_identity":_stage_identity(root,target,stamp,raw,graph_path,execution,manifest,files)}
    _require(result==staged and client.endpoint()==endpoint and client.input_dir().resolve(strict=True)==target,
             "staged director proof or endpoint changed")
    return result
