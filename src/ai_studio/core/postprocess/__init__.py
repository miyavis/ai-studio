"""Explicit offline derivatives of approved finished movies, without new music."""
from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
import tempfile

from ai_studio.core.media.publication import publish_file
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.production.pipeline import _bytes, _sha
from ai_studio.core.production.director_phase import PROJECT_CLAIM
from . import evidence, media

BASE = "output/postprocess/recipes"
PROFILES = {"source": None, "1080p": (1920, 1080), "2k": (2560, 1440), "4k": (3840, 2160)}
METHODS = ("lanczos", "motion")
FPS_CHOICES = ("source", 48, 60)


def _destination(root, value):
    value = storage.relative(value)
    parts = value.split("/")
    if (len(parts) != 2 or parts[0] != "output" or Path(value).suffix.lower() != ".mp4"
            or parts[-1].lower().startswith((".", "_", "shot_", "candidate"))):
        raise ValueError("派生成片需写入 output/ 下新的普通 MP4")
    return value, storage.checked(root, value)


def _fps(value):
    if value == "source":
        return 24
    if type(value) is int and value in (48, 60):
        return value
    raise ValueError("帧率只能是 source、48 或 60")


def _ticks(frame, fps):
    # Half-up rounding of *cumulative* cuts. Never round each shot separately.
    return (2 * frame * fps + 24) // 48


def _build(root, export_id, *, profile, fps, method, destination):
    if profile not in PROFILES or method not in METHODS:
        raise ValueError("未知分辨率或处理方式")
    target = _fps(fps)
    motion = method == "motion"
    if motion != (target != 24):
        raise ValueError("48/60fps 必须显式使用 motion；原帧率只能使用 lanczos")
    source = evidence.export_record(root, export_id)
    rel, path = _destination(root, destination)
    if rel == source["relpath"]:
        raise ValueError("不可覆盖批准源成片")
    size = source["size"]
    if (not isinstance(size, list) or len(size) != 2 or any(type(x) is not int or not 2 <= x <= 8192
                                                            or x % 2 for x in size)):
        raise ValueError("源成片画幅无效")
    width,height = size
    if motion and (min(size) < 32 or width*height > 2560*1440):
        raise ValueError("CPU 运动补帧只支持 32 像素以上、QHD 像素数以内的源成片；拒绝高风险内存负载")
    destsize = PROFILES[profile] or size
    if profile != "source" and height > width:
        destsize = tuple(reversed(destsize))
    if list(destsize) == size and not motion:
        raise ValueError("没有分辨率或帧率变化；无需重复有损编码")
    caps = media.capabilities(motion=motion)
    src = storage.checked(root, source["relpath"])
    source_info = media.video_info(src, frames=source["frames"], fps=24, size=size, exact_timestamps=True)
    audio = media.audio_signature(src, source_info["has_audio"])
    if evidence.fingerprint(root, source["relpath"]) != source["sha256"]:
        raise ValueError("源成片在实际媒体核验时改变")
    cuts = [{**row, "output_start_frame": _ticks(row["start_frame"], target),
             "output_end_frame": _ticks(row["end_frame"], target)} for row in source["cuts"]]
    output = {"destination": rel, "size": list(destsize), "fps": target,
              "frames": _ticks(source["frames"], target)}
    recipe = {"schema_version": 1, "source": source, "output": output, "cuts": cuts,
              "profile": profile, "method": method, "tools": caps, "audio": audio,
              "quality": "CPU 传统 Lanczos 缩放；" + ("逐镜运动估计补帧" if motion else "原帧率"),
              "audio_policy": "逐包复制并核验原音轨，无新音乐、不变速",
              "cut_policy": "独立镜头处理，不跨正式切点插值；累计切点半帧以内量化",
              "requires_visual_review": True}
    return {**recipe, "plan_id": _sha(_bytes(recipe))}, path


def plan(project_dir, export_id, *, profile="source", fps="source", method="lanczos", destination):
    root = storage.root_path(project_dir)
    record, dst = _build(root, export_id, profile=profile, fps=fps, method=method, destination=destination)
    existing = dst.exists()
    return {"status": "ready" if not existing else "destination_exists", **record}


def render(project_dir, export_id, *, profile="source", fps="source", method="lanczos", destination,
           plan_id, _project_claim_held=False, guard_external=None):
    root = storage.root_path(project_dir)
    storage.ident(plan_id, 64, "postprocess plan ID")
    lock = nullcontext(True) if _project_claim_held else storage.claim(root, PROJECT_CLAIM, create=True)
    with lock as acquired:
        if not acquired:
            raise ValueError("工作台已有运行中的工程任务；稍后再试")
        current, dst = _build(root, export_id, profile=profile, fps=fps, method=method, destination=destination)
        if current["plan_id"] != plan_id:
            raise ValueError("源成片、工具或处理设置与已查看计划不一致")
        prefix = f"{BASE}/{plan_id}"
        src = current["source"]
        expected = current["output"]

        def guard():
            if guard_external:
                guard_external()
            if evidence.export_record(root, export_id) != src:
                raise ValueError("原成片或正式批准记录发生变化")
            if media.capabilities(motion=method == "motion") != current["tools"]:
                raise ValueError("FFmpeg/ffprobe 业务能力发生变化")

        def existing_result():
            result = storage.document(root, f"{prefix}/result.json")
            if (storage.document(root, f"{prefix}/plan.json") != current or result.get("plan_id") != plan_id
                    or result.get("status") != "derived" or result.get("export_id") != export_id
                    or result.get("audio") != current["audio"] or result.get("method") != method
                    or result.get("profile") != profile or result.get("requires_visual_review") is not True
                    or any(result.get(k) != v for k,v in expected.items())
                    or evidence.fingerprint(root, expected["destination"]) != result.get("sha256")):
                raise ValueError("已有目标与已验证的派生收据不符，不覆盖")
            info = media.video_info(dst, frames=expected["frames"], fps=expected["fps"],
                                    size=expected["size"], exact_timestamps=True)
            if media.audio_signature(dst, info["has_audio"]) != current["audio"]:
                raise ValueError("已有派生成片不再符合批准原音轨，不覆盖")
            return result

        guard()
        if dst.exists():
            return existing_result()
        dst.parent.mkdir(parents=True, exist_ok=True)
        storage.publish(root, f"{prefix}/plan.json", _bytes(current), guard=guard)
        with tempfile.TemporaryDirectory(prefix=".postprocess-", dir=dst.parent) as name:
            work = Path(name)
            staged = work/"source.mp4"
            with staged.open("xb") as out:
                if evidence.fingerprint(root, src["relpath"], copy_to=out) != src["sha256"]:
                    raise ValueError("源成片复制时发生变化")
            files = [media.render_cut(staged, row, expected["size"], expected["fps"], work, index,
                                      motion=method == "motion") for index,row in enumerate(current["cuts"])]
            listing = work/"cuts.list"
            listing.write_text("".join(f"file {f.name}\n" for f in files), encoding="utf-8")
            candidate = work/"delivery.mp4"
            has_audio = current["audio"] is not None
            args = ["-f","concat","-safe","1","-i",listing]
            if has_audio:
                args += media.movie_input(staged)
            media.ff([*args, "-map", "0:v:0", *(["-map","1:a:0"] if has_audio else ["-an"]),
                      "-sn","-dn","-map_metadata","-1","-map_chapters","-1","-c","copy",
                      "-video_track_timescale","60000","-movflags","+faststart",candidate],
                     timeout=max(180, min(3600, src["frames"]//8)))
            info = media.video_info(candidate, frames=expected["frames"], fps=expected["fps"],
                                    size=expected["size"], exact_timestamps=True)
            if info["has_audio"] != has_audio or media.audio_signature(candidate, has_audio) != current["audio"]:
                raise ValueError("派生音轨内容、时长或时间戳与批准成片原轨不同，不发布")
            digest = evidence.fingerprint(work, candidate.name)
            result = {"status":"derived", "plan_id":plan_id, "export_id":export_id, **expected,
                      "sha256":digest, "audio":current["audio"], "method":method, "profile":profile,
                      "requires_visual_review":True}
            storage.publish(root, f"{prefix}/result.json", _bytes(result), guard=guard)
            publish_file(candidate, storage.checked(root, expected["destination"]), digest, guard=guard)
        return result


def _records(root, directory, file):
    base = storage.directory(root, directory)
    if not base.exists():
        return
    for entry in sorted(base.iterdir())[:128]:
        try:
            storage.ident(entry.name,64,"record identifier")
            yield entry.name, storage.document(root, f"{directory}/{entry.name}/{file}")
        except (OSError,ValueError,KeyError,TypeError):
            continue


def status(project_dir):
    # Metadata-only catalog. Consumers must use their verified media snapshot
    # for preview; plan() authenticates the complete media and receipts.
    root = storage.root_path(project_dir)
    exports, derivatives = [], []
    for ident,row in _records(root, evidence.EXPORTS, "export.json"):
        try:
            rel, file = _destination(root, row["destination"])
            if not file.exists(): continue
            exports.append({"export_id":ident,"source":rel,"source_sha256":row["sha256"],
                            "size":row["size"],"frames":row["frames"],"fps":row["fps"],
                            "verification":"recorded_manifest_only"})
        except (ValueError,OSError,KeyError,TypeError):
            continue
    for ident,row in _records(root, BASE, "result.json"):
        try:
            rel, file = _destination(root,row["destination"])
            if not file.exists(): continue
            derivatives.append({"plan_id":ident,"destination":rel,"sha256":row["sha256"],
                                "size":row["size"],"frames":row["frames"],"fps":row["fps"],
                                "verification":"recorded_manifest_only"})
        except (ValueError,OSError,KeyError,TypeError):
            continue
    return {"exports":exports,"derivatives":derivatives,"profiles":list(PROFILES),
            "methods":list(METHODS),"fps_choices":list(FPS_CHOICES)}
