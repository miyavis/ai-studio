"""Compile explicit scene/shot sound cues to one verified 48 kHz timeline."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import math

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.asset_tasks.flows.intent import flow_intent
from ai_studio.core.music import selected_track
from ai_studio.core.music.storage import sha_object
from ai_studio.core.production.director_phase import settings
from ai_studio.core.comfy.h3_grid import DIRECTOR_MIN_EDIT_SECONDS, uses_director_h3_timing
from ai_studio.core.project.director_init import _read, _parse
from . import library

RATE = 48000
FPS = 24
MAX_SECONDS = 600
MAX_CUES = 128
_ROLES = {"op","ed","theme","character","bgm","ambience","sfx","silence"}
_CUE_FIELDS = {"id","role","source","start_seconds","end_seconds","offset_seconds","gain_db",
               "fade_in_seconds","fade_out_seconds","scene_id","shot_id"}


def enabled(project):
    prod = project.get("production")
    config = prod.get("soundtrack") if isinstance(prod,dict) else None
    if config is None or config is False or isinstance(config,dict) and config.get("enabled") is False:
        return False
    storage.fail(isinstance(config,dict) and config.get("enabled") is True,
                 "production.soundtrack 必须显式 enabled:true/false")
    return True


def _time(value,label):
    storage.fail(type(value) in (int,float) and math.isfinite(value) and 0 <= value <= MAX_SECONDS,
                 f"{label} 必须是 0～{MAX_SECONDS} 秒的有限数")
    return Decimal(str(value))


def samples(value,label="时间"):
    return int((_time(value,label)*RATE).to_integral_value(rounding=ROUND_HALF_UP))


def _label(value,label):
    storage.fail(isinstance(value,str) and 0 < len(value)<=128 and value==value.strip()
                 and value.isprintable(), f"{label} 需要明确的非空标识")
    return value


def _db(value,lo,hi,label):
    storage.fail(type(value) in (int,float) and math.isfinite(value) and lo<=value<=hi,
                 f"{label} 需要 {lo}～{hi} dB 的有限数")
    return float(value)


def _shot_windows(project):
    prod = project["production"]
    storage.fail(prod.get("fps",project.get("fps",FPS)) == FPS,"声音时间轴要求与正式视频一致的 24fps")
    shots = project.get("shots")
    storage.fail(isinstance(shots,list) and 1<=len(shots)<=150
                 and all(isinstance(s,dict) and type(s.get("shot_id")) is int and s["shot_id"]>0 for s in shots),
                 "声音时间轴需要 1～150 个明确正整数镜号；长片按集拆分")
    rows = {}
    minimum = DIRECTOR_MIN_EDIT_SECONDS if uses_director_h3_timing(project) else 4
    position = Decimal(0)
    def tick(t):
        return int((t*FPS).to_integral_value(rounding=ROUND_HALF_UP))* (RATE//FPS)
    for shot in sorted(shots,key=lambda s:s["shot_id"]):
        sid = shot["shot_id"]
        duration = _time(shot.get("duration"),f"镜 {sid} 时长")
        storage.fail(sid not in rows and minimum<=duration<=15,f"声音时间轴须镜号唯一、每镜 {minimum}～15 秒")
        begin,end = tick(position),tick(position+duration)
        rows[sid] = {"shot_id":sid,"start_sample":begin,"end_sample":end}
        position += duration
    total = tick(position)
    storage.fail(0 < total <= MAX_SECONDS*RATE,"声音时间轴限 10 分钟")
    scenes = {}
    flow = prod.get("flow",{})
    authored = flow.get("scenes") if isinstance(flow,dict) else None
    if authored is not None:
        storage.fail(isinstance(authored,list) and all(isinstance(s,dict) for s in authored),"场次格式无效")
        consumed = []
        for scene in authored:
            label = _label(scene.get("id"),"scene_id")
            ids = scene.get("shot_ids")
            storage.fail(label not in scenes and isinstance(ids,list) and bool(ids)
                         and all(type(sid) is int for sid in ids)
                         and ids==list(rows)[len(consumed):len(consumed)+len(ids)],
                         "场次必须按镜号顺序划分")
            consumed.extend(ids)
            scenes[label] = (rows[ids[0]]["start_sample"],rows[ids[-1]]["end_sample"])
        storage.fail(consumed==list(rows),"场次必须覆盖全部镜头")
    else:
        previous = None
        for shot in sorted(shots,key=lambda s:s["shot_id"]):
            scene = shot.get("scene_id")
            if scene is None:
                continue
            label = _label(scene,"scene_id")
            bounds = rows[shot["shot_id"]]
            if label in scenes:
                storage.fail(previous==label,"同名场次必须连续")
                scenes[label] = (scenes[label][0],bounds["end_sample"])
            else:
                scenes[label] = (bounds["start_sample"],bounds["end_sample"])
            previous = label
    return rows,scenes,total


def _cue(value,shots,scenes,total):
    storage.fail(isinstance(value,dict) and not set(value)-_CUE_FIELDS,"无效声音 Cue 字段")
    ident = _label(value.get("id"),"cue.id")
    role = value.get("role")
    storage.fail(isinstance(role,str) and role in _ROLES,"未知 Cue 角色")
    start,end = samples(value.get("start_seconds"),ident+" 起秒"),samples(value.get("end_seconds"),ident+" 止秒")
    storage.fail(0<=start<end<=total,f"Cue {ident} 的范围超出正片时间轴")
    row = {"id":ident,"role":role,"start_sample":start,"end_sample":end}
    if "scene_id" in value:
        scene = _label(value["scene_id"],"scene_id")
        storage.fail(scene in scenes and scenes[scene][0]<=start<end<=scenes[scene][1],
                     f"Cue {ident} 必须在声明场次内")
        row["scene_id"] = scene
    if "shot_id" in value:
        sid = value["shot_id"]
        storage.fail(type(sid) is int and sid in shots and shots[sid]["start_sample"]<=start<end<=shots[sid]["end_sample"],
                     f"Cue {ident} 必须在声明镜头内")
        row["shot_id"] = sid
    storage.fail(role!="sfx" or "shot_id" in row,"单镜音效必须明确 shot_id")
    if role=="silence":
        storage.fail(not set(value)&{"source","offset_seconds","gain_db","fade_in_seconds","fade_out_seconds"},
                     "silence 不接受音频来源或增益；只静音非对白声轨")
        return row
    source = value.get("source")
    storage.fail(isinstance(source,dict),"Cue 需要明确批准音频来源")
    if not (set(source)=={"selected"} and source["selected"] is True):
        storage.fail(set(source)=={"asset_id","sha256"},"Cue 仅允许明确素材版本或已定稿主音轨")
        library.asset_id(source["asset_id"])
        storage.ident(source["sha256"],64,"Cue source SHA")
    offset = samples(value.get("offset_seconds"),ident+" 原音起秒")
    fade_in = samples(value.get("fade_in_seconds"),ident+" 淡入")
    fade_out = samples(value.get("fade_out_seconds"),ident+" 淡出")
    storage.fail(fade_in+fade_out<=end-start,"淡入淡出之和不可超过 Cue 时长")
    storage.fail(offset+end-start<=MAX_SECONDS*RATE,"原音区间超出支持范围")
    row.update(source=source,offset_sample=offset,fade_in_samples=fade_in,fade_out_samples=fade_out,
               gain_db=_db(value.get("gain_db"),-60,12,ident+" 增益"))
    return row


def _authoring(project):
    storage.fail(enabled(project),"未启用声音 Cue 时间轴")
    prod = project["production"]
    storage.fail(prod.get("kind")=="comic" and settings(project) is not None,
                 "声音 Cue 时间轴仅用于已初始化的动画导演流程")
    config = prod["soundtrack"]
    storage.fail(not set(config)-{"enabled","duck_db","dialogue_gain_db","master_gain_db","cues"},
                 "production.soundtrack 包含不支持的字段")
    shots,scenes,total = _shot_windows(project)
    entries = config.get("cues")
    storage.fail(isinstance(entries,list) and len(entries)<=MAX_CUES,"声音 Cue 列表超过上限或格式错误")
    cues = [_cue(item,shots,scenes,total) for item in entries]
    storage.fail(len({c["id"] for c in cues})==len(cues),"Cue ID 必须唯一")
    controls = {"duck_db":_db(config.get("duck_db",-12),-60,0,"对白压低"),
                "dialogue_gain_db":_db(config.get("dialogue_gain_db",0),-60,12,"对白增益"),
                "master_gain_db":_db(config.get("master_gain_db",-3),-60,6,"输出增益")}
    return shots,scenes,total,sorted(cues,key=lambda r:(r["start_sample"],r["id"])),controls


def validate_edit(root, proposed_project):
    """Pure structural check for draft editing; no source approval/read required."""
    if not enabled(proposed_project):
        return {"valid":True,"enabled":False}
    _authoring(proposed_project)
    return {"valid":True,"enabled":True}


def _merged(windows):
    merged=[]
    for a,b in sorted(windows):
        if merged and a<=merged[-1][1]:
            merged[-1][1]=max(b,merged[-1][1])
        else:
            merged.append([a,b])
    return merged


def _dialogue(intent, shots, controls):
    voices,duck = [],[]
    for shot in intent["timeline"]["shots"]:
        details = shot.get("dialogue") or {}
        source = details.get("audio")
        if source is None:
            continue
        sid = shot["shot_id"]
        bounds = shots[sid]
        begin = bounds["start_sample"]
        count = samples(source["duration_seconds"],"批准对白长度")
        offset = samples(source["offset_seconds"],"批准对白原音起秒")
        storage.fail(0<count<=bounds["end_sample"]-begin,"批准对白不适合当前量化镜头时长")
        windows=[]
        for item in details.get("windows",[]):
            a,b = samples(item["start_seconds"],"对白窗起"),samples(item["end_seconds"],"对白窗止")
            storage.fail(0<=a<b<=count,"对白窗口超出批准音频")
            windows.append([begin+a,begin+b])
        storage.fail(windows,"对白必须有已批准发声窗口")
        duck.extend(windows)
        voices.append({"shot_id":sid,"speaker":details["speaker"],"mode":details["mode"],
                       "start_sample":begin,"end_sample":begin+count,"offset_sample":offset,
                       "windows":windows,"gain_db":controls["dialogue_gain_db"],
                       "source":{"kind":"approved-dialogue","path":source["path"],"sha256":source["sha256"],
                                 "duration_seconds":source["source_duration_seconds"]}})
    return voices,_merged(duck)


def _bind_sources(root,cues):
    tracks={}
    for cue in cues:
        if cue["role"]=="silence":
            continue
        source = cue["source"]
        key = sha_object(source)
        if key not in tracks:
            if source == {"selected":True}:
                row = selected_track(root,required=True)
                tracks[key] = {"kind":"selected","path":row["relpath"],"sha256":row["sha256"],
                               "duration_seconds":row["duration"],"approval_id":row["approval_id"],
                               "candidate_id":row["candidate_id"],"mode":row["mode"]}
            else:
                asset = library.read_asset(root,source["asset_id"],source["sha256"],require_approved=True)
                tracks[key] = {"kind":"library","asset_id":asset["asset_id"],"path":asset["path"],
                               "sha256":asset["sha256"],"duration_seconds":asset["duration_seconds"],
                               "approval_id":asset["approval_id"],"provenance":asset["source"]}
        cue["source"] = tracks[key]
        count = cue["end_sample"]-cue["start_sample"]
        storage.fail(cue["offset_sample"]+count<=samples(cue["source"]["duration_seconds"],"音频源时长"),
                     f"Cue {cue['id']} 需要的音频区间超出已批准源，禁止循环或补齐")
    return cues


def plan(project_dir):
    root=library.root_path(project_dir)
    raw=_read(root,"project.json",8<<20)
    project=_parse(raw)
    shots,scenes,total,cues,controls=_authoring(project)
    intent=flow_intent(project,root)
    storage.fail(intent is not None and intent.get("formal_ready") is True,
                 "对白/场次编排尚未就绪："+"；".join((intent or {}).get("blocked_reasons",[])))
    voices,duck=_dialogue(intent,shots,controls)
    _bind_sources(root,cues)
    silence=_merged((c["start_sample"],c["end_sample"]) for c in cues if c["role"]=="silence")
    count=sum(c["end_sample"]-c["start_sample"] for c in cues+voices if c.get("role")!="silence")
    storage.fail(count<=4*total+RATE*60,"重叠 Cue/对白总量超出离线混音预算")
    # A crossfade is an explicit overlapping fade-out and fade-in, not a
    # guessed transition. Overlap without the required fades is layered audio.
    overlaps=[]
    score=[c for c in cues if c["role"] in _ROLES-{"silence","sfx"}]
    for i,left in enumerate(score):
        for right in score[i+1:]:
            if right["start_sample"]>=left["end_sample"]:
                break
            overlap=min(left["end_sample"],right["end_sample"])-right["start_sample"]
            crossfade=(right["end_sample"]>=left["end_sample"] and
                       right["fade_in_samples"]>=overlap and left["fade_out_samples"]>=overlap)
            overlaps.append({"from":left["id"],"to":right["id"],"samples":overlap,"crossfade":crossfade})
    # Merge speech intervals close enough that a short gain recovery would
    # produce an audible pump. Keep true authored windows in the evidence.
    ramp=RATE//50   # 20 ms lead/release, no changes to source/shot pacing.
    envelope=[]
    for a,b in duck:
        if envelope and a-envelope[-1][1]<=2*ramp:
            envelope[-1][1]=b
        else:
            envelope.append([a,b])
    info={"schema_version":1,"scope":"approved-local-animation-soundtrack","sample_rate":RATE,
          "fps":FPS,"total_samples":total,"duration_seconds":total/RATE,
          "shots":list(shots.values()),"scenes":{k:list(v) for k,v in scenes.items()},
          "cues":cues,"dialogue":voices,"duck_windows":duck,
          "duck_envelope_windows":envelope,"duck_ramp_samples":ramp,"silence_windows":silence,
          "controls":controls,"overlaps":overlaps}
    storage.fail(_read(root,"project.json",8<<20)==raw,"计划读取期间工程发生变化")
    return info | {"plan_id":sha_object(info)}
