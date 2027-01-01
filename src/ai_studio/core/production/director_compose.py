"""Frame-exact delivery from approved, immutable director materials only."""
from __future__ import annotations

from contextlib import nullcontext
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
import tempfile
import wave

from ai_studio.core.media.publication import publish_file
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.project import decision as delegation
from ai_studio.core.director.dialogue import _AUDIO_FORMATS
from ai_studio.core.media.utils import CFG, encoding_ffmpeg_bin, ffprobe_bin, parse_target_size, run_ffmpeg, srt_time
from . import pipeline as p
from .director_phase import DIRECTOR_DIR, PROJECT_CLAIM, selected_attempts, settings

_FPS = 24
_MAX_VIDEO = 256 << 20
_MAX_AUDIO = 256 << 20
_MAX_EXPORT_SECONDS = 3600
_COMMON = ["-v", "error", "-xerror", "-nostdin", "-n", "-protocol_whitelist", "file"]
_VIDEO_MAP = {".mp4": "mov", ".webm": "matroska", ".mkv": "matroska", ".mov": "mov"}


def _ff(args, *, timeout=180):
    try:
        return run_ffmpeg([*_COMMON, *args], timeout=timeout, binary=encoding_ffmpeg_bin())
    except subprocess.SubprocessError as exc:
        raise ValueError("FFmpeg 合成失败；未发布新成片") from exc


def _input(path, format_name):
    return ["-f", format_name, *(["-enable_drefs", "0"] if format_name == "mov" else []), "-i", str(path)]


def _stage(root, record, work, name, limit, formats):
    rel = record["path"]
    src = storage.checked(root, rel)
    if src.suffix.lower() not in formats or src.stat().st_nlink != 1:
        raise p.Blocked("成片素材不是独立的已批准本地格式")
    data = storage.bounded(root, rel, limit)
    if p._sha(data) != record["sha256"]:
        raise p.Blocked("已批准的合成素材摘要已变化")
    dst = work / (name + src.suffix.lower())
    dst.write_bytes(data)
    return _input(dst, formats[src.suffix.lower()])


def _probe(path):
    exe = ffprobe_bin()
    if not exe:
        raise FileNotFoundError("需要 ffprobe 核验正式成片帧数及音轨")
    args = [exe, "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0",
            "-show_entries", "stream=codec_type,avg_frame_rate,nb_frames,duration,width,height",
            "-of", "json", "-i", str(path)]
    try:
        return json.loads(subprocess.run(args, timeout=25, check=True, capture_output=True).stdout)["streams"]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        raise ValueError("无法独立核验实际成片或镜头") from exc


def _check_video(path, frames, size, *, sound=None):
    tracks = _probe(path)
    expected = ["video"] + (["audio"] if sound is not None else [])
    if [s["codec_type"] for s in tracks] != expected:
        raise p.Blocked("输出音视频流类型异常，未发布")
    v = tracks[0]
    if (int(v.get("nb_frames", 0)) != frames or Fraction(v["avg_frame_rate"]) != _FPS
            or (v["width"], v["height"]) != size):
        raise p.Blocked("输出真实帧数、帧率或画布不符；不会用重复帧补齐")
    if sound is not None:
        found = float(tracks[1]["duration"])
        if not math.isfinite(found) or abs(found - sound) > 0.05:
            raise p.Blocked("输出音轨不匹配批准时长")


def _cut_filter(path, route):
    """Use identical frame indices for delivery and episodic visual checks."""
    count = route["timing"]["frames"]
    if type(count) is not int or count < 1:
        raise ValueError("无效的剪辑帧数")
    selection = f"trim=end_frame={count}"
    if route.get("render_mode") == "h3-director-fl2va":
        rendered = route["render_frames"]
        if type(rendered) is not int or rendered < count or count < 2:
            raise ValueError("无效的首尾帧采样范围")
        tracks = _probe(path)
        if len(tracks) != 1 or int(tracks[0].get("nb_frames", 0)) != rendered:
            raise p.Blocked("FL2VA 实际总帧数未核验，不能保证保留两个端点")
        if rendered > count:
            end, tail = rendered - 1, count - 1
            selection = f"select='eq(n,round(round(n*{tail}/{end})*{end}/{tail}))'"
    return selection


def _normalize(root, artifact, route, work, i, size):
    source = _stage(root, artifact, work, f"source-{i:04d}", _MAX_VIDEO, _VIDEO_MAP)
    w, h = size
    count = route["timing"]["frames"]
    output = work / f"cut-{i:04d}.mp4"
    selection = _cut_filter(Path(source[-1]), route)
    filters = (f"{selection},setpts=N/({_FPS}*TB),"
               f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
               f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p")
    _ff([*source, "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
         "-vf", filters, "-frames:v", str(count), "-c:v", "libx264", "-threads", "2",
         "-preset", "veryfast", "-crf", "19", "-r", str(_FPS), output])
    _check_video(output, count, size)
    Path(source[-1]).unlink()
    return output


def _voice_slot(root, row, work, i):
    frames = row["route"]["timing"]["frames"]
    design = row.get("dialogue") or {}
    audio = design.get("audio")
    output = work / f"voice-{i:04d}.wav"
    sample_count = frames * (48000 // _FPS)
    if audio is None:
        input_args = ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        filters = f"atrim=end_sample={sample_count}"
    else:
        input_args = _stage(root, audio, work, f"voice-source-{i:04d}", _MAX_AUDIO, _AUDIO_FORMATS)
        offset = round(audio["offset_seconds"] * 48000)
        count = round(audio["duration_seconds"] * 48000)
        if not 0 < count <= sample_count:
            raise p.Blocked("批准对白超出本镜帧窗，拒绝裁掉台词或变速")
        audio_source = input_args[-1]
        excerpt = work / f"voice-verified-{i:04d}.wav"
        cut = f"aresample=48000,atrim=start_sample={offset}:end_sample={offset+count},asetpts=PTS-STARTPTS"
        _ff([*input_args, "-map", "0:a:0", "-vn", "-sn", "-dn", "-af", cut,
             "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", excerpt])
        with wave.open(str(excerpt), "rb") as decoded:
            if decoded.getnframes() != count:
                raise p.Blocked("已批准的对白区间没有完整解码；不会用静音掩盖丢失的声音")
        Path(audio_source).unlink()
        input_args = _input(excerpt, "wav")
        filters = f"apad=whole_len={sample_count},atrim=end_sample={sample_count}"
    _ff([*input_args, "-map", "0:a:0", "-vn", "-sn", "-dn", "-af", filters,
         "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", output])
    if audio is not None:
        Path(input_args[-1]).unlink()
    return output


def _comic_track(root, project):
    from ai_studio.core.music import selected_track
    track = selected_track(root, required=False)
    if project.get("music") and track is None:
        raise p.Blocked("工程声明了漫剧配乐；先明确试听并定稿器乐音轨，或明确移除配乐配置")
    if track and track["mode"] != "instrumental":
        raise p.Blocked("漫剧正式背景音乐需要已批准的器乐音轨")
    return track


def _comic_subtitle_documents(plan, mix=None):
    delays = (mix or {}).get("dialogue_start_samples", {})
    rows = plan["shots"]
    cues = []
    for row in rows:
        design = row.get("dialogue") or {}
        text = row["shot"].get("narration")
        windows = design.get("windows") or []
        if isinstance(text, str) and text.strip() and windows:
            time = (row["route"]["timing"]["start_frame"] / _FPS
                    + delays.get(str(row.get("shot_id")), 0) / 48_000)
            subtitle = " ".join(text.splitlines()).strip()
            cues.extend([str(len(cues) // 4 + 1),
                         f"{srt_time(time + windows[0]['start_seconds'])} --> {srt_time(time + windows[-1]['end_seconds'])}",
                         subtitle, ""])
    return {"字幕.srt": ("\n".join(cues) + ("\n" if cues else "")).encode("utf-8")}


def _comic_audio_and_subtitles(root, project, plan, work, total, *, approved_mix=None, track=None):
    rows = plan["shots"]
    docs = _comic_subtitle_documents(plan, approved_mix)
    # An explicit soundtrack mix already contains the approved dialogue and
    # cue buses exactly once. Never regenerate speech or add fallback BGM.
    if approved_mix is not None:
        audio = _stage(root, approved_mix, work, "approved-mix", _MAX_AUDIO, _AUDIO_FORMATS)
        return audio, ["-map", "1:a:0"], total, docs
    has_dialogue = any((row.get("dialogue") or {}).get("audio") for row in rows)
    # Supply ambience only when the user has an authorized source; never mix
    # an unapproved video model's voice or native generated background music.
    args = []
    if has_dialogue:
        voices = [_voice_slot(root, row, work, i) for i, row in enumerate(rows)]
        listing = work / "voices.list"
        listing.write_text("".join(f"file {f.name}\n" for f in voices), encoding="utf-8")
        args = ["-f", "concat", "-safe", "1", "-i", str(listing)]
    if track:
        args += _stage(root, {**track, "path": track["relpath"]}, work, "bgm", _MAX_AUDIO, _AUDIO_FORMATS)
    if not args:
        return [], [], None, docs
    size = round(total * 48000)
    bgm = f"aresample=48000,volume=0.1,apad=whole_len={size},atrim=end_sample={size}"
    if has_dialogue and track:
        mapping = ["-filter_complex", f"[2:a:0]{bgm}[bg];[1:a:0][bg]amix=inputs=2:duration=first[mix]",
                   "-map", "[mix]"]
    elif track:
        mapping = ["-map", "1:a:0", "-af", bgm]
    else:
        mapping = ["-map", "1:a:0"]
    return args, mapping, total, docs


def _destination(root, rel, *, create=True, draft=False):
    rel = storage.relative(rel)
    parts = rel.split("/")
    expected_parent = ["output", "drafts"] if draft else ["output"]
    if (parts[:-1] != expected_parent or Path(rel).suffix.lower() != ".mp4"
            or parts[-1].lower().startswith(("shot_", "candidate", "_"))):
        raise p.Blocked("草片仅可输出到 output/drafts/ 下新 MP4" if draft else
                        "正式交付仅可输出到工程 output/ 下新的非镜头 MP4 文件")
    path = storage.checked(root, rel, mkdir=create)
    if path.exists():
        raise FileExistsError("目标成片已存在；取新名称，不覆盖")
    return rel, path


def _compose_contract(root, plan_id, selection, destination, *, draft=False, mix_id=None):
    from ai_studio.core.music_timeline import require_approved_timeline, subtitle_documents
    _, project, plan = p._context(root, _reuse_asset_snapshot=True)
    spec = settings(project)
    if not spec or spec["phase"] != "video" or project.get("compose", True) is not True:
        raise p.Blocked("只有明确授权合成的导演台视频阶段可交付成片")
    p._match(plan, plan_id)
    p._review(root, plan, "check")
    kind = project["production"]["kind"]
    if mix_id is not None and (kind != "comic" or draft):
        raise p.Blocked("complete mix is available only for a formal comic export")
    proofs = [] if kind == "comic" and not draft else None
    shots = selected_attempts(root, project, plan, selection, "video", {}, visual_proofs=proofs)
    timeline = None
    if kind == "mv":
        timeline = require_approved_timeline(root, expected_timeline_id=plan["production_flow"]["timeline_id"])
    rows, total_frames = plan["shots"], 0
    for row in rows:
        timing = row["route"]["timing"]
        if timing["fps"] != _FPS or timing["start_frame"] != total_frames:
            raise p.Blocked("当前镜头时间轴不是完整连续的 24fps 帧窗")
        total_frames = timing["end_frame"]
    total_seconds = total_frames / _FPS
    if not 0 < total_seconds <= _MAX_EXPORT_SECONDS:
        raise p.Blocked("导出限 1 小时；请按章节拆分")
    size = parse_target_size(project.get("delivery_size") or (CFG.get("delivery_size") or {}).get(kind)
                             or ((1376, 768) if kind == "mv" else (768, 1376)))
    if max(size) > 8192 or any(x < 16 or x % 2 for x in size):
        raise p.Blocked("MP4 交付宽高必须为 16–8192 的偶数")
    if timeline is not None and total_frames != timeline["total_frames"]:
        raise p.Blocked("镜头交付帧数与批准音乐时间轴不一致")
    approved_mix = None
    track = None
    if kind == "comic" and not draft:
        from ai_studio.core import soundtrack
        if soundtrack.enabled(project):
            if mix_id is not None:
                raise p.Blocked("an enabled soundtrack must use its own approved mix")
            approved_mix = soundtrack.require_mix(root)
            if approved_mix["duration_seconds"] != total_seconds:
                raise p.Blocked("当前批准的声音混音与正式镜头帧数不一致")
        else:
            track = _comic_track(root, project)
            if mix_id is not None:
                from .editorial_mix import require
                approved_mix = require(root, plan, shots, proofs, mix_id, track)
    rel, dst = _destination(root, destination, create=False, draft=draft)
    export_data = {"production_plan_id": plan_id, "selection": shots, "destination": rel,
                   "size": list(size),
                   "frames": total_frames, "fps": _FPS,
                   "soundtrack": None if draft else timeline["audio"] if timeline is not None else
                                 approved_mix if mix_id is not None else
                                 ({"kind":"approved-soundtrack-mix",**{key:approved_mix[key] for key in
                                   ("plan_id","path","sha256","duration_seconds","approval_id")}}
                                  if approved_mix is not None else
                                  track)}
    if not draft:
        docs = subtitle_documents(timeline, project.get("title", root.name)) if timeline is not None else _comic_subtitle_documents(plan, approved_mix)
        export_data["sidecar_sha256"] = {name:p._sha(data) for name,data in docs.items()}
    if proofs is not None:
        export_data["visual_review_proofs"] = proofs
    return project, plan, shots, timeline, approved_mix, size, total_frames, export_data


def compose_binding(project_dir, plan_id, selection, destination, *, mix_id=None):
    """Read-only exact selected clips, output and currently authorized audio binding."""
    root = storage.root_path(project_dir)
    return _compose_contract(root, plan_id, selection, destination, mix_id=mix_id)[-1]


def compose(project_dir, plan_id, selection, destination, *, _project_claim_held=False, guard_external=None, decision_ref=None, draft=False, mix_id=None):
    """Explicit selection of each reviewed clip; assemble and publish a new MP4."""
    from ai_studio.core.music_timeline import subtitle_documents

    if draft and decision_ref is not None:
        raise p.Blocked("草片不是正式交付决策")
    root = storage.root_path(project_dir)
    lock = nullcontext(True) if _project_claim_held else storage.claim(root, PROJECT_CLAIM, create=True)
    with lock as acquired:
        if not acquired:
            raise p.Blocked("该工程有运行中的工作台任务或编辑，请重试")
        if guard_external is not None:
            guard_external()
        project, plan, shots, timeline, approved_mix, size, total_frames, binding = _compose_contract(
            root, plan_id, selection, destination, draft=draft, mix_id=mix_id)
        rows = plan["shots"]
        total_seconds = total_frames / _FPS
        rel, dst = _destination(root, binding["destination"], draft=draft)
        fields = delegation.approval_fields(root, binding, "select_final",
                                             "explicit-human-video-selection", decision_ref)
        export_data = binding | fields
        ident = p._sha(p._bytes(export_data))
        export = f"{DIRECTOR_DIR}/exports/{ident}"

        def guard():
            if guard_external is not None:
                guard_external()
            if decision_ref is not None:
                delegation.require_action(root, decision_ref["run_id"], "select_final", binding)
                delegation.verify_decision(root, decision_ref, action="select_final", binding=binding)
            if p.plan_project(root)["plan_id"] != plan_id:
                raise p.Blocked("合成期间音轨、镜头或工程已变化，未发布")
            p._review(root, plan, "check")
            if "visual_review_proofs" in binding:
                from .visual_review import check_proofs
                check_proofs(root, binding["visual_review_proofs"])
            if mix_id is not None:
                from .editorial_mix import require
                if require(root, plan, shots, binding["visual_review_proofs"], mix_id, _comic_track(root, project)) != approved_mix:
                    raise p.Blocked("editorial mix approval changed during composition")
            elif approved_mix is not None:
                from ai_studio.core import soundtrack
                if soundtrack.require_mix(root) != approved_mix:
                    raise p.Blocked("合成期间批准的声音混音已变化，未交付")
            elif not draft and timeline is None and _comic_track(root, project) != binding["soundtrack"]:
                raise p.Blocked("合成期间批准的配乐已变化，未交付")
            if plan.get("video_carry_forward"):
                from .video_adoption import adopted_videos
                adopted=adopted_videos(root,project,plan)
                for item in shots:
                    if "adoption" in item:
                        original=adopted.get(item["shot_id"])
                        if original is None or any(original[key]!=item[key] for key in ("attempt_id","artifact","adoption")):
                            raise p.Blocked("adopted video evidence changed during composition")
            from .layer_candidates import check_selected
            check_selected(root, plan, shots)
            for item in shots:
                p._artifact(root, item["artifact"])

        with tempfile.TemporaryDirectory(prefix=".director-compose-", dir=dst.parent) as folder:
            work = Path(folder)
            files = [_normalize(root, take["artifact"], row["route"], work, i, size)
                     for i, (take, row) in enumerate(zip(shots, rows))]
            listing = work / "cuts.list"
            listing.write_text("".join(f"file {f.name}\n" for f in files), encoding="utf-8")
            video = ["-f", "concat", "-safe", "1", "-i", str(listing)]
            if draft:
                audio, mapping, sound, documents = [], [], None, {}
            elif timeline is not None:
                track = timeline["audio"]
                audio = _stage(root, {**track, "path": track["relpath"]}, work, "soundtrack", _MAX_AUDIO, _AUDIO_FORMATS)
                mapping = ["-map", "1:a:0"]
                sound = track["duration"]
                documents = subtitle_documents(timeline, project.get("title", root.name))
            else:
                audio, mapping, sound, documents = _comic_audio_and_subtitles(
                    root, project, plan, work, total_seconds, approved_mix=approved_mix,
                    track=binding["soundtrack"] if approved_mix is None else None)
            temp_output = work / "assembled.mp4"
            _ff([*video, *audio, "-map", "0:v:0", *mapping, "-sn", "-dn", "-map_metadata", "-1",
                 "-map_chapters", "-1", "-c:v", "copy", *(["-c:a", "aac", "-b:a", "192k"] if mapping else ["-an"]),
                 "-movflags", "+faststart", temp_output], timeout=max(180, round(total_seconds * 3)))
            _check_video(temp_output, total_frames, size, sound=sound)
            digest = p._file_sha(temp_output)
            if draft:
                publish_file(temp_output, storage.checked(root, rel), digest, guard=guard)
                return {**binding, "status": "draft", "sha256": digest, "formal_delivery": False}
            if {name:p._sha(data) for name,data in documents.items()} != binding["sidecar_sha256"]:
                raise p.Blocked("subtitle documents differ from approved delivery binding")
            for name, data in documents.items():
                storage.publish(root, f"{export}/{name}", data, guard=guard)
            document_paths = {name: f"{export}/{name}" for name in documents}
            result = {**export_data, "status": "composed", "sha256": digest, "sidecars": document_paths}
            storage.publish(root, f"{export}/export.json",
                            p._bytes({k: v for k, v in result.items() if k != "status"}), guard=guard)
            # Publishing last makes a preexisting or concurrent destination fail
            # without overwriting. The manifest is not a claim that it exists.
            publish_file(temp_output, storage.checked(root, rel), digest, guard=guard)
        return {**result, "export_id": ident}
