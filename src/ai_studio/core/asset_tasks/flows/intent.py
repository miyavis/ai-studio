"""Authored MV/animation structure and local approved-source checks only."""
from __future__ import annotations

from decimal import Decimal
from collections import defaultdict
from bisect import bisect_right

from ai_studio.core.director import dialogue as direction
from ..ledger import storage

_MAX_SHOTS = 2048
_MAX_MARKERS = 10000


def _object(value, label, keys=None):
    if not isinstance(value, dict) or (keys is not None and set(value) - keys):
        raise ValueError(f"invalid flow {label} fields")
    return value


def _label(value, label):
    if not isinstance(value, str) or not value.strip() or len(value)>160 or not value.isprintable():
        raise ValueError(f"flow {label} must be nonempty printable text")
    return value.strip()


def _time(value, label, *, positive=False):
    if type(value) not in (int,float) or not 0 <= value <= 86400 or (positive and value==0):
        raise ValueError(f"invalid flow {label} seconds")
    return Decimal(str(value))


def _rows(value, label, limit, *, required=False):
    if not isinstance(value,list) or len(value)>limit or (required and not value):
        raise ValueError(f"flow {label} must be a {'nonempty ' if required else ''}list (max {limit})")
    return value


def _shots(project):
    shots=_rows(project.get('shots'),'shots',_MAX_SHOTS,required=True)
    ids=[s.get('shot_id') if isinstance(s,dict) else None for s in shots]
    if not all(type(x) is int and 0<x<2**63 for x in ids) or len(set(ids))!=len(ids):
        raise ValueError('flow requires unique positive numeric shot IDs')
    rows=[]; time=Decimal(0)
    for shot in sorted(shots,key=lambda s:s['shot_id']):
        length=_time(shot.get('duration'),'shot.duration',positive=True)
        end=time+length
        if end>86400: raise ValueError('flow timeline exceeds one day')
        rows.append((shot,time,end)); time=end
    return rows,time


def _interval(begin,end):
    return {'start_seconds':float(begin),'end_seconds':float(end)}


def _verified_audio(root, audio):
    # Record and recheck the exact approved local file before and after the probe.
    root=storage.root_path(root)
    before=storage.version(root,audio['path'])
    result=direction._verify_audio(root,audio)
    if storage.version(root,audio['path'])!=before:
        raise ValueError('approved flow audio changed during verification')
    return result


def _mv_sections(spec, rows, total, markers):
    sections=[]; ids=set(); cursor=Decimal(0)
    for raw in _rows(spec.get('sections'),'MV sections',_MAX_SHOTS,required=True):
        row=_object(raw,'section',{'id','label','start_seconds','end_seconds'})
        sid=_label(row.get('id'),'section.id')
        begin=_time(row.get('start_seconds'),'section.start_seconds')
        end=_time(row.get('end_seconds'),'section.end_seconds',positive=True)
        if sid in ids or begin!=cursor or not begin<end<=total:
            raise ValueError('MV sections must be unique and contiguous over the shot timeline')
        ids.add(sid); cursor=end
        sections.append((sid,_label(row.get('label',sid),'section.label'),begin,end))
    if cursor!=total: raise ValueError('MV sections must fully cover the shot timeline')
    section_ids=defaultdict(list); shot_sections=defaultdict(list)
    which=0
    for shot,begin,end in rows:
        while sections[which][3]<=begin: which+=1
        i=which
        while i<len(sections) and sections[i][2]<end:
            sid=sections[i][0]
            section_ids[sid].append(shot['shot_id']); shot_sections[shot['shot_id']].append(sid)
            i+=1
    starts=[begin for _,_,begin,_ in sections]
    section_markers=defaultdict(list)
    for t,label in markers: section_markers[sections[bisect_right(starts,t)-1][0]].append({'time':float(t),'label':label})
    return [{'id':sid,'label':label,**_interval(begin,end),'shot_ids':section_ids[sid],
             'markers':section_markers[sid]} for sid,label,begin,end in sections],shot_sections


def _markers(prod,total):
    authored=_object(prod.get('timeline',{}),'production.timeline')
    markers=[]
    for row in _rows(authored.get('markers',[]),'timeline.markers',_MAX_MARKERS):
        row=_object(row,'timeline marker')
        t=_time(row.get('time'),'marker.time')
        if t>=total: raise ValueError('MV marker falls outside the right-open shot timeline')
        markers.append((t,_label(row.get('label'),'marker.label')))
    return sorted(markers,key=lambda x:x[0])


def _music_editorial(root, result):
    # This is authoritative for formal production. Content/duration and active
    # music approval IDs are revalidated by the timeline API on every read.
    from ai_studio.core.music_timeline import require_approved_timeline
    if root is None:
        result["blocked_reasons"].append("需要本机核验已定稿音轨和已批准的音乐时间轴")
        return "needs_review"
    timeline = require_approved_timeline(root)
    result["timeline_id"] = timeline["timeline_id"]
    result["timeline"] = {key: timeline[key] for key in ("fps", "total_frames", "duration_seconds", "shots",
                                                         "sections", "phrases", "markers", "captions")}
    result["timeline"]["order_basis"] = "approved-music-timeline"
    result["soundtrack"] = {**timeline["audio"], "path": timeline["audio"]["relpath"],
                            "duration_seconds": timeline["audio"]["duration"],
                            "offset_seconds": 0, "approved": True, "binding_status": "approved-source"}
    result["editorial_checks"] = ["以已批准曲段、乐句与独立字幕作为剪辑依据",
                                  "演唱镜头单独绑定原音轨并人工检查口型"]
    return "ready"


def _mv(project, root, prod, spec, rows, total, result):
    markers=_markers(prod,total)
    sections,shot_sections=_mv_sections(spec,rows,total,markers)
    result['timeline']['sections']=sections
    shot_starts=[start for _,start,_ in rows]
    assigned=defaultdict(list)
    for t,label in markers:
        i=bisect_right(shot_starts,t)-1
        assigned[i].append({'time':float(t),'label':label,'shot_seconds':float(t-shot_starts[i])})
    for i,row in enumerate(result['timeline']['shots']):
        row.update(section_ids=shot_sections[row['shot_id']],markers=assigned[i])
    result['editorial_checks']=['核对段落情绪和节拍切点','核对镜头节奏、人物与服装持续性',
                                '若有演唱，人工对照原批准音轨核对口部时序']
    if not markers:
        result['findings'].append({'code':'mv_no_markers','severity':'warning','message':'未声明节拍标记；未推断节拍。'})
    if spec.get('audio') is None:
        result['blocked_reasons'].append('MV 缺少已授权且固定摘要的现有音轨；仅允许企划与素材准备')
        return 'needs_review'
    audio=direction._audio_record(spec['audio'],float(total))
    if _time(audio['duration_seconds'],'audio.duration_seconds',positive=True)!=total:
        raise ValueError('MV soundtrack length must equal the authored shot timeline without padding or retiming')
    music=project.get('music') or {}
    if not isinstance(music,dict): raise ValueError('invalid flow project.music')
    if 'source_file' in music and storage.relative(music['source_file'])!=audio['path']:
        raise ValueError('music.source_file differs from approved production.flow.audio.path')
    if root is None:
        result['blocked_reasons'].append('MV 音轨尚未验证本机字节和时长；仅允许企划与素材准备')
        return 'needs_review'
    result['soundtrack']={**_verified_audio(root,audio),'binding_status':'advisory_only'}
    return 'ready'


def _scene_rows(spec, rows):
    order=[s['shot_id'] for s,_,_ in rows]
    if 'scenes' in spec:
        scenes=[]; seen=set(); matched=[]
        for raw in _rows(spec['scenes'],'scenes',_MAX_SHOTS,required=True):
            scene=_object(raw,'scene',{'id','label','shot_ids'})
            sid=_label(scene.get('id'),'scene.id')
            ids=_rows(scene.get('shot_ids'),'scene.shot_ids',_MAX_SHOTS,required=True)
            if sid in seen or not all(type(x) is int for x in ids) or ids!=order[len(matched):len(matched)+len(ids)]:
                raise ValueError('animation scenes must uniquely partition shots in ascending shot_id order')
            seen.add(sid); matched.extend(ids)
            scenes.append({'id':sid,'label':_label(scene.get('label',sid),'scene.label'),'shot_ids':ids.copy()})
        if matched!=order: raise ValueError('animation scenes must include every shot exactly once')
        return scenes
    scenes=[]; seen=set()
    for shot,_,_ in rows:
        sid=_label(shot.get('scene_id'),'shot.scene_id or explicit scenes')
        if not scenes or sid!=scenes[-1]['id']:
            if sid in seen: raise ValueError('non-contiguous scene_id needs explicit editorial scenes')
            seen.add(sid); scenes.append({'id':sid,'label':sid,'shot_ids':[]})
        scenes[-1]['shot_ids'].append(shot['shot_id'])
    return scenes


def _animation(project, root, spec, rows, result):
    scenes=_scene_rows(spec,rows)
    by_id={r['shot_id']:r for r in result['timeline']['shots']}
    for scene in scenes:
        ids=scene['shot_ids']; scene.update(start_seconds=by_id[ids[0]]['start_seconds'],end_seconds=by_id[ids[-1]]['end_seconds'])
        for sid in ids: by_id[sid]['scene']=scene['id']
    result['timeline']['scenes']=scenes
    result['editorial_checks']=['核对场次、视线、轴线与动作承接','核对服装、道具状态与反应镜头',
                                '逐镜核对对白、画外音时间和口部证据，不自动判口型同步']
    for shot,_,_ in rows:
        sid=shot['shot_id']
        normalized=direction.normalize_dialogue(project,shot)
        if normalized is None:
            if shot.get('narration') or shot.get('speaker') or shot.get('lip_sync') is True:
                result['blocked_reasons'].append(f'shot {sid}: dialogue intent must be explicit in production.dialogue')
            continue
        audio=normalized['audio']
        if audio is not None and root is None:
            result['blocked_reasons'].append(f'shot {sid}: dialogue audio has not been verified locally')
        if audio is not None and root is not None:
            verified_root=storage.root_path(root)
            before=storage.version(verified_root,audio['path'])
        plan=direction.plan_dialogue(project,shot,root)
        if audio is not None and root is not None and storage.version(verified_root,audio['path'])!=before:
            raise ValueError(f'shot {sid}: dialogue audio changed during verification')
        by_id[sid]['dialogue']={k:plan[k] for k in ('mode','speaker','listeners','mouth_visible','windows','audio','binding_status')}
        for item in plan['findings']:
            if item['severity']=='blocked': result['blocked_reasons'].append(f"shot {sid}: {item['message']}")
            else: result['findings'].append({'shot_id':sid,**item})


def flow_intent(project, root=None):
    """Read-only current editorial evidence; formal_ready never implies approval or renderability."""
    prod=project.get('production') if isinstance(project,dict) else None
    if not isinstance(prod,dict) or 'flow' not in prod: return None
    spec=prod['flow']
    if spec is False or (isinstance(spec,dict) and spec.get('enabled') is False): return None
    result={'schema_version':1,'status':'blocked','formal_ready':False,'mode':None,
            'blocked_reasons':[],'findings':[],'timeline':{},'soundtrack':None,'editorial_checks':[]}
    try:
        spec=_object(spec,'production.flow')
        mode=spec.get('mode')
        if spec.get('enabled') is not True or mode not in ('mv','animation'):
            raise ValueError('flow requires enabled:true and mode mv or animation')
        result['mode']=mode
        _object(spec,'production.flow',{'enabled','mode'} | ({'sections','audio'} if mode=='mv' else {'scenes'}))
        if prod.get('enabled') is not True or prod.get('kind')!=('mv' if mode=='mv' else 'comic'):
            raise ValueError('flow requires production.enabled and production.kind mv (MV) or comic (animation)')
        assets=prod.get('asset_tasks')
        if not isinstance(assets,dict) or assets.get('enabled') is not True:
            raise ValueError('flow requires production.asset_tasks.enabled:true')
        rows,total=_shots(project)
        result['timeline']={'order_basis':'ascending-shot-id','duration_seconds':float(total),
                            'shots':[{'shot_id':s['shot_id'],**_interval(begin,end)} for s,begin,end in rows]}
        if mode=='mv':
            from ai_studio.core.music_timeline import is_music_timeline
            music_mode = is_music_timeline(project)
            if "director" in prod and not music_mode:
                raise ValueError("统一 MV 导演台需要 production.timeline.mode=music")
            result['status'] = (_music_editorial(root, result) if music_mode else
                                _mv(project,root,prod,spec,rows,total,result))
        else:
            _animation(project,root,spec,rows,result)
            if "director" in prod and root is not None:
                # Explicit scene/shot cue timelines own all sound mixing and
                # can include authorized opening/ending songs. Do not apply
                # the old global instrumental fallback as a second BGM.
                from ai_studio.core.soundtrack.timeline import enabled as soundtrack_enabled
                if soundtrack_enabled(project):
                    result["background_music"] = None
                    result["soundtrack_mode"] = "explicit-cues"
                else:
                    from ai_studio.core.music import selected_track
                    track = selected_track(root, required=False)
                    if track is not None and track["mode"] != "instrumental":
                        raise ValueError("漫剧正式背景音乐需要已批准的器乐音轨")
                    result["background_music"] = track
            result['status']='blocked' if result['blocked_reasons'] else 'ready'
        result['formal_ready']=not result['blocked_reasons'] and result['status']=='ready'
        if result['formal_ready'] and result['findings']: result['status']='needs_review'
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,OverflowError) as exc:
        result['blocked_reasons'].append(str(exc)); result['status']='blocked'; result['formal_ready']=False
    return result
