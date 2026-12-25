"""Sample-bounded offline mixing of authorized existing audio; no composition model."""
from __future__ import annotations

from array import array
from contextlib import ExitStack
import math
from pathlib import Path
import re
import sys
import wave

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.director.dialogue import _AUDIO_FORMATS
from ai_studio.core.media.utils import run_ffmpeg
from ai_studio.core.project.director_init import _read
from .timeline import RATE, MAX_SECONDS

_BLOCK = RATE  # One second, bounded independent of episode length.
_MAX_SOURCE = 128 << 20
_MAX_STAGED = 512 << 20
_SCORE = {"op","ed","theme","character","bgm","ambience"}
_COMMON = ["-hide_banner","-v","error","-xerror","-nostdin","-n","-protocol_whitelist","file"]


def _ff(args, *, timeout=120, verbose=False):
    flags = _COMMON if not verbose else ["-hide_banner","-v","info","-xerror","-nostdin","-n","-protocol_whitelist","file"]
    return run_ffmpeg([*flags,*args],timeout=timeout)


def _stage_source(root, record, folder, index, cache):
    key = (record["path"],record["sha256"])
    if key in cache:
        return cache[key]
    file = storage.relative(record["path"])
    suffix = Path(file).suffix.casefold()
    storage.fail(suffix in _AUDIO_FORMATS,"声音输入不是受支持的明确音频格式")
    data = _read(root,file,_MAX_SOURCE)
    storage.fail(storage.sha(data)==record["sha256"],"批准音频源发生变化")
    storage.fail(sum(f.stat().st_size for f in cache.values())+len(data)<=_MAX_STAGED,
                 "本集独立原音体积超过混音预算")
    target = folder / f"source-{index:04d}{suffix}"
    target.write_bytes(data)
    cache[key]=target
    return target


def _extract(root, item, folder, index, cache):
    src = _stage_source(root,item["source"],folder,index,cache)
    suffix = src.suffix.casefold()
    demux = _AUDIO_FORMATS[suffix]
    count = item["end_sample"]-item["start_sample"]
    offset = item["offset_sample"]
    filters=[f"aresample={RATE}",f"atrim=start_sample={offset}:end_sample={offset+count}",
             "asetpts=PTS-STARTPTS", f"volume={item['gain_db']}dB"]
    fade_in,fade_out = item.get("fade_in_samples",0),item.get("fade_out_samples",0)
    if fade_in:
        filters.append(f"afade=t=in:ss=0:ns={fade_in}:curve=tri")
    if fade_out:
        filters.append(f"afade=t=out:ss={count-fade_out}:ns={fade_out}:curve=tri")
    dst=folder / f"clip-{index:04d}.raw"
    _ff(["-f",demux,*(["-enable_drefs","0"] if demux=="mov" else []),"-i",str(src),
         "-map","0:a:0","-vn","-sn","-dn","-af",",".join(filters),
         "-ar",str(RATE),"-ac","2","-c:a","pcm_f32le","-f","f32le",str(dst)])
    storage.fail(dst.stat().st_size==count*8,"解码音频长度不足，禁止补齐或变速: " + str(item.get("id",item.get("shot_id"))))
    bus = "dialogue" if item["source"]["kind"]=="approved-dialogue" else "score" if item.get("role") in _SCORE else "sfx"
    return {"start":item["start_sample"],"end":item["end_sample"],"bus":bus,"file":dst}


def _gain(db):
    return 10 ** (db / 20)


def _floats(stream,count):
    data=stream.read(count*4)
    storage.fail(len(data)==count*4,"混音临时源读取不足")
    values=array("f")
    values.frombytes(data)
    if sys.byteorder!="little":
        values.byteswap()
    return values


def _write(stream,values):
    if sys.byteorder!="little":
        values.byteswap()
    stream.write(values.tobytes())


def _mix_samples(clips, plan, out):
    # Explicit authored dialogue windows and intentional silence windows
    # determine only the non-dialogue buses. No invented speech detector, no
    # automatic peak normalization/limiting, no double mix of speech.
    total=plan["total_samples"]
    controls=plan["controls"]
    duck, silence=plan["duck_envelope_windows"],plan["silence_windows"]
    ramp=plan["duck_ramp_samples"]
    duck_gain,master=_gain(controls["duck_db"]),_gain(controls["master_gain_db"])
    peak=0.0
    with ExitStack() as stack:
        streams=[(clip,stack.enter_context(clip["file"].open("rb"))) for clip in clips]
        destination=stack.enter_context(out.open("xb"))
        for begin in range(0,total,_BLOCK):
            end=min(begin+_BLOCK,total)
            size=(end-begin)*2
            buffers={bus:array("f",[0.0])*size for bus in ("score","sfx","dialogue")}
            for clip,fp in streams:
                a,b=max(clip["start"],begin),min(clip["end"],end)
                if a>=b:
                    continue
                fp.seek((a-clip["start"])*8)
                samples=_floats(fp,(b-a)*2)
                target=buffers[clip["bus"]]
                start=(a-begin)*2
                for i,value in enumerate(samples):
                    target[start+i]+=value
            # Piecewise linear, sample-accurate score attenuation uses a short
            # approved lead/release ramp around the actual dialogue windows.
            # The cue's independent fade envelopes remain in its stem.
            d=[(a,b) for a,b in duck if a-ramp<end and b+ramp>begin]
            s=[(max(a,begin),min(b,end)) for a,b in silence if a<end and b>begin]
            boundaries={begin,end,*(v for pair in s for v in pair)}
            boundaries.update(v for a,b in d for v in (a-ramp,a,b,b+ramp) if begin<v<end)
            boundaries=sorted(boundaries)
            score,sfx,dialogue=(buffers[key] for key in ("score","sfx","dialogue"))
            output=array("f",[0.0])*size
            for a,b in zip(boundaries,boundaries[1:]):
                muted=any(x<=a<y for x,y in s)
                atten,step=1.0,0.0
                window=next(((x,y) for x,y in d if x-ramp<=a<y+ramp),None)
                if window is not None:
                    x,y=window
                    if a<x:
                        step=-(1-duck_gain)/ramp
                        atten=1+step*(a-(x-ramp))
                    elif a<y:
                        atten=duck_gain
                    else:
                        step=(1-duck_gain)/ramp
                        atten=duck_gain+step*(a-y)
                for j in range(a-begin,b-begin):
                    i=2*j
                    gain=atten+step*(j-(a-begin))
                    for ch in (i,i+1):
                        value=(dialogue[ch]+(0.0 if muted else score[ch]*gain+sfx[ch]))*master
                        if not math.isfinite(value):
                            raise ValueError("混音包含无效样本")
                        peak=max(peak,abs(value))
                        output[ch]=value
            storage.fail(peak<=1.0,"混音样本过载（削波）；请降低轨道/总线增益，不自动压限")
            _write(destination,output)
    storage.fail(out.stat().st_size==total*8,"混音最终样本数不符")
    return peak


def _verify_wav(path,samples):
    with wave.open(str(path),"rb") as wav:
        storage.fail(wav.getnchannels()==2 and wav.getsampwidth()==2 and wav.getframerate()==RATE
                     and wav.getcomptype()=="NONE" and wav.getnframes()==samples,
                     "混音输出不是 48kHz 双声道、精确样本数 PCM WAV")


def _loudness(path):
    result=_ff(["-f","wav","-i",str(path),"-map","0:a:0","-af","ebur128=peak=true","-f","null","-"],
               timeout=max(120,MAX_SECONDS*2),verbose=True)
    summary=result.stderr.rsplit("Summary:",1)[-1]
    loud=re.search(r"Integrated loudness:\s*I:\s*(-?\d+(?:\.\d+)?|-[Ii][Nn][Ff])\s*LUFS",summary)
    true_peak=re.search(r"True peak:\s*Peak:\s*(-?\d+(?:\.\d+)?|-[Ii][Nn][Ff])\s*dBFS",summary)
    storage.fail(loud is not None and true_peak is not None,"FFmpeg 未提供可验证的响度/真实峰值报告")
    def number(value):
        return None if value.casefold()=="-inf" else float(value)
    peak=number(true_peak.group(1))
    storage.fail(peak is None or peak<=0.0,"输出真实峰值超过 0 dBTP；请降低总线增益")
    return {"integrated_lufs":number(loud.group(1)),"true_peak_dbtp":peak,
            "loudness_method":"ffmpeg-ebur128-true-peak"}


def render_mix(root,plan,folder):
    """Render clipped intervals with FFmpeg and bounded PCM bus mixing."""
    folder=Path(folder)
    cache={}
    items=[c for c in plan["cues"] if c["role"]!="silence"]+plan["dialogue"]
    clips=[_extract(root,item,folder,i,cache) for i,item in enumerate(items)]
    raw=folder/"mix.raw"
    peak=_mix_samples(clips,plan,raw)
    out=folder/"mix.wav"
    _ff(["-f","f32le","-ar",str(RATE),"-ac","2","-i",str(raw),
         "-map","0:a:0","-map_metadata","-1","-c:a","pcm_s16le",str(out)])
    _verify_wav(out,plan["total_samples"])
    metrics=_loudness(out)
    if peak==0:
        metrics["integrated_lufs"]=None  # No finite integrated loudness for absolute silence.
    metrics.update(sample_peak=peak,sample_peak_dbfs=20*math.log10(peak) if peak else None,
                   silence=peak==0,clipping=False,total_samples=plan["total_samples"])
    return out,metrics
