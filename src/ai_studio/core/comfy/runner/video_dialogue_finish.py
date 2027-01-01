"""GET-only history proof and offline mux of an original approved PCM excerpt."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from decimal import Decimal

from ai_studio.core.media.publication import publish_tree
from ai_studio.core.asset_tasks.gate import _regular, _safe_image_path
from ai_studio.core.comfy import client
from ai_studio.core.comfy.history_identity import graph_matches
from ai_studio.core.comfy.environment import loopback
from ai_studio.core.media.utils import ffmpeg_bin,ffprobe_bin
from .video_dialogue import (FPS,_directory,_hash,_json,_read,_require,bound_inputs,
                             director_execution_graph,stage_evidence,verified_packet)

_MAX_VIDEO=512<<20


def _history(plan, job, graph, expected_endpoint):
    _require(client.endpoint()==expected_endpoint and loopback(expected_endpoint),'仅可检查同一本机 ComfyUI 实例')
    response=client._get_json(expected_endpoint+'/history/'+job,timeout=10,operation='核验原作业',retries=0)
    rec=response.get(job) if isinstance(response,dict) else None
    _require(isinstance(rec,dict),'找不到原作业，不会重新提交')
    status=rec.get('status') or {}
    _require(status.get('completed') is True and status.get('status_str')=='success','原作业未明确成功')
    prompt=rec.get('prompt')
    _require(isinstance(prompt,list) and len(prompt)>=3 and prompt[1]==job and
             graph_matches(prompt[2], _hash(graph), encode=_json),'原作业没有运行完全匹配的已准备图')
    outputs=rec.get('outputs')
    _require(isinstance(outputs,dict) and set(outputs)=={'7'},'不是唯一的 SaveVideo 输出')
    result=outputs['7']
    _require(isinstance(result,dict),'无效的 SaveVideo 结果')
    active=[v for k,v in result.items() if k in ('videos','gifs','images') and v]
    _require(not any(k not in ('videos','gifs','images','animated') for k in result)
             and len(active)==1 and isinstance(active[0],list) and len(active[0])==1,
             '需唯一已完成的视频文件')
    item=active[0][0]
    _require(isinstance(item,dict) and item.get('type')=='output' and
             item.get('subfolder')=='dialogue_take' and isinstance(item.get('filename'),str)
             and re.fullmatch(re.escape(plan['plan_id'][:24])+r'_[0-9]+_?\.mp4',item['filename']),
             '原作业输出不符合准备图指定的前缀与命名空间')
    directory=client.output_dir().resolve(strict=True)
    return directory/_safe_image_path(directory,'dialogue_take/'+item['filename'])


def _content(path, expected=None, dst=None, *, limit=_MAX_VIDEO):
    _regular(path)
    size=path.stat().st_size
    _require(0<size<=limit,'媒体缺失或超过大小上限')
    h=hashlib.sha256(); n=0
    with path.open('rb') as source:
        while chunk:=source.read(1<<20):
            n+=len(chunk)
            _require(n<=limit,'媒体大小发生变化')
            h.update(chunk)
            if dst: dst.write(chunk)
    _require(n==size and (expected is None or h.hexdigest()==expected),'视频内容与已审 SHA-256 不符')
    return h.hexdigest()


def _run(args, *, timeout=120):
    try:
        return subprocess.run(args,check=True,timeout=timeout,stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE).stdout
    except (OSError,subprocess.SubprocessError) as e:
        raise ValueError('FFmpeg / FFprobe 无法验证或处理媒体') from e


def _video(path, n, plan, *, output=False, audio=False):
    demux='matroska' if output else 'mov'
    common=[ffprobe_bin(),'-v','error','-protocol_whitelist','file','-f',demux]+(['-enable_drefs','0'] if not output else [])
    info=json.loads(_run(common+['-show_streams','-of','json','-i',str(path)],timeout=25))
    streams=info['streams']; kinds=[s['codec_type'] for s in streams]
    _require(kinds==(['video','audio'] if audio else ['video']),'视频含不允许的流（原候选必须静音）')
    vid=streams[0]
    _require((vid['width'],vid['height'])==(plan['width'],plan['height']), '视频尺寸与已绑定图的画幅不一致')
    _require(0<vid['width']<=4096 and 0<vid['height']<=4096 and vid['width']*vid['height']<=4096*2160
             and vid.get('disposition',{}).get('attached_pic')==0 and bool(vid.get('codec_name')),
             '不是受支持的独立视频轨')
    _require(vid.get('r_frame_rate')=='24/1','需要 24 fps 视频：不做重定时或补帧')
    frames=json.loads(_run(common+['-select_streams','v:0','-read_intervals',f'%+#{n+8}',
                    '-show_frames','-show_entries','frame=best_effort_timestamp_time','-of','json','-i',str(path)]))['frames']
    _require(len(frames)==n and all(abs(Decimal(f['best_effort_timestamp_time'])-Decimal(i)/FPS)
                                  <=Decimal('.001') for i,f in enumerate(frames)),
             '候选的真实帧数/时间戳不符合批准时轴')
    if audio:
        _require(streams[1]['codec_name'].startswith('pcm_'),'输出不含预期无损 PCM')
    return vid


def _mux(original,clip,final,work,plan):
    # Preserve every approved audio sample, including its rests. No secondary
    # soundtrack, resampling, stretching, padding, synthesizer or model call.
    video=work/'visual.mkv'
    common=[ffmpeg_bin(),'-hide_banner','-v','error','-nostdin','-n','-protocol_whitelist','file']
    _run(common+['-f','mov','-enable_drefs','0','-i',str(original),'-map','0:v:0','-an','-sn','-dn',
                 '-map_metadata','-1','-vf',f"trim=end_frame={plan['shot_frames']},setpts=PTS-STARTPTS",
                 '-c:v','ffv1','-threads','2','-fs',str(_MAX_VIDEO),str(video)])
    if clip is None:
        video.rename(final)
    else:
        _run(common+['-f','matroska','-i',str(video),'-f','wav','-i',str(clip),
                     '-map','0:v:0','-map','1:a:0','-c','copy','-map_metadata','-1',str(final)])
    _video(final,plan['shot_frames'],plan,output=True,audio=clip is not None)
    if clip:
        digest=_run([ffmpeg_bin(),'-v','error','-protocol_whitelist','file','-f','matroska','-i',str(final),
                     '-map','0:a:0','-c:a','copy','-f','hash','-hash','sha256','pipe:1']).decode().strip()
        _require(digest.lower()=='sha256='+plan['pcm_selection']['pcm_sha256'],
                 '合成后音轨不是批准的逐样本原声')


def _scope(root,sid,ident,job,video_sha256):
    _require(isinstance(job,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,96}',job),'原作业 ID 无效')
    _require(isinstance(video_sha256,str) and re.fullmatch(r'[a-f0-9]{64}',video_sha256),
             '必须明确指定人工检查过的静音视频 SHA-256')
    root,base,plan,files=verified_packet(root,sid,ident)
    endpoint=client.endpoint()
    _require(loopback(endpoint),'只支持同一本机 ComfyUI 实例')
    server_inputs=client.input_dir().resolve(strict=True)
    execution = director_execution_graph(files) if 'director' in plan else None
    stamp,raw=stage_evidence(root,base,plan,files,endpoint,server_inputs,graph=execution)
    _directory(root,stamp.parent.relative_to(root))
    _require(_read(stamp,len(raw))==raw,'没有通过 stage 确认的当前实例及输入目录')
    if execution is not None:
        _require(_read(stamp.with_suffix('.graph_api.json'), len(execution)) == execution,
                 '本机预检过的执行图已经变化')
    source=_history(plan,job,execution if execution is not None else files['graph_api.json'],endpoint)
    for name,data in bound_inputs(plan,files).items():
        _require(_read(server_inputs/_safe_image_path(server_inputs,name),len(data))==data,
                 '实例内的已绑定输入已变化或缺失')
    return root,base,plan,files,endpoint,source


def review_take(root,sid,ident,job,video_sha256,*,roi=None,observations=None):
    from ai_studio.core.production.lip_sync_qc import inspect_lip_sync
    root,base,plan,files,endpoint,source=_scope(root,sid,ident,job,video_sha256)
    if roi is not None:
        _require(isinstance(roi,dict) and roi.get('video_sha256')==video_sha256,'嘴部区域未绑定本次候选 SHA')
        roi={k:v for k,v in roi.items() if k!='video_sha256'}
    if observations is not None:
        _require(isinstance(observations,dict) and observations.get('video_sha256')==video_sha256,'观察数据未绑定本次候选 SHA')
    _require(roi is None or observations is None,'ROI 和观察数据只能选择一种')
    with tempfile.TemporaryDirectory(prefix='dialogue-review-') as tmp:
        tmp=Path(tmp)
        with (tmp/'shot.mp4').open('xb') as dst: _content(source,video_sha256,dst)
        _video(tmp/'shot.mp4',plan['render_frames'],plan)
        audio=None; window=None
        if plan['finish_audio_input']:
            (tmp/'clip.wav').write_bytes(files['input/'+plan['finish_audio_input']])
            audio={'path':'clip.wav','sha256':plan['clip_sha256'],'approved':True}
            window={'video_start':0,'audio_start':0,'duration':plan['audio']['duration_seconds'],
                    'speech_windows':[[x['start_seconds'],x['end_seconds']] for x in plan['windows']]}
        review=inspect_lip_sync(tmp,{'path':'shot.mp4','sha256':video_sha256,'kind':'video'},audio,
            speaker=plan['speaker'],window=window,roi=roi,observations=observations,mode=plan['mode'])
    *_,new_endpoint,new_source=_scope(root,sid,ident,job,video_sha256)
    _require(new_source==source and endpoint==new_endpoint,'作业位置已变化')
    _content(source,video_sha256)
    scope={'plan_id':ident,'prompt_id':job,'graph_sha256':plan['graph_sha256'],
           'video_sha256':video_sha256,'original_audio':plan['audio'],'clip_sha256':plan['clip_sha256'],
           'windows':plan['windows'],'speaker':plan['speaker'],'mode':plan['mode']}
    report={**review,'scope':scope,'manual_review_required':True,
            'provenance':'history_graph_and_current_staged_bytes_verified_not_runtime_byte_attestation',
            'take_scope_id':_hash(_json(scope)),'formal_repair_credential':False}
    if report.get('status')!='blocked':
        # A take review is not the separate formal production repair credential.
        report['take_review_id']=_hash(_json({'scope':scope,'roi':roi,'observations':observations,'result':review}))
    return report


def finish_take(root, sid, ident, job, video_sha256):
    root,base,plan,files,endpoint,source=_scope(root,sid,ident,job,video_sha256)
    pin={'plan_id':ident,'graph_sha256':plan['graph_sha256'],'prompt_id':job,
         'source_video_sha256':video_sha256,'source_clip_sha256':plan['clip_sha256']}
    fid=_hash(_json(pin))
    rel=Path(plan['bundle'])/'finished'/fid
    parent=_directory(root,rel.parent,create=True)
    candidate=rel/'candidate.mkv'
    receipt={**pin,'status':'candidate_needs_review','candidate':candidate.as_posix(),
             'finish_id':fid,'mouth_accuracy_verified':False,
             'provenance':'history_graph_and_current_staged_bytes_verified_not_runtime_byte_attestation'}
    def guard():
        *_,current_endpoint,same=_scope(root,sid,ident,job,video_sha256)
        _require(current_endpoint==endpoint and same==source,'作业位置已变化')
        _content(same,video_sha256)
        _directory(root,rel.parent)
    def existing():
        archive=_directory(root,rel)
        record=json.loads(_read(archive/'receipt.json',8192))
        _require(isinstance(record,dict) and {k:v for k,v in record.items() if k!='candidate_sha256'}==receipt,
                 '已有候选收据异常，不覆盖')
        _require(record.get('candidate_sha256')==_content(archive/'candidate.mkv'),'已有候选被修改，不覆盖')
        guard()
        return record
    if (root/rel).exists(): return existing()
    with tempfile.TemporaryDirectory(prefix='.mix-',dir=parent) as folder:
        tmp=Path(folder); original=tmp/'original.mp4'
        with original.open('xb') as dst: _content(source,video_sha256,dst)
        _video(original,plan['render_frames'],plan)
        clip=None
        if plan['finish_audio_input']:
            clip=tmp/'clip.wav';clip.write_bytes(files['input/'+plan['finish_audio_input']])
        archive=tmp/'result';archive.mkdir();final=archive/'candidate.mkv'
        _mux(original,clip,final,tmp,plan)
        record={**receipt,'candidate_sha256':_content(final)}
        (archive/'receipt.json').write_bytes(_json(record))
        try: publish_tree(archive, root/rel, guard=guard)
        except OSError:
            if not (root/rel).is_dir(): raise
            return existing()
    return record
