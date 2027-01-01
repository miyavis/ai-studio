"""Comic editorial tools. Only existing approved materials, no generation or promotion."""
from __future__ import annotations

from collections import Counter
from io import BytesIO
from pathlib import Path
import tempfile

from PIL import Image

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.director import drama
from . import director_compose as compose
from . import director_phase, pipeline as p
from .video_continuity import inspect_video_continuity
from .video_commands import _dialogue_review_scope, _normalize_lip_evidence
from .lip_sync_qc import inspect_lip_sync


def _selected(project_dir, pid, selection, kind, *, partial=False):
    root = storage.root_path(project_dir)
    contracts = {}
    _, project, plan = p._context(root, _image_contracts=contracts, _reuse_asset_snapshot=True)
    spec = director_phase.settings(project)
    if not spec or project["production"]["kind"] != "comic":
        raise p.Blocked("仅适用于漫剧导演流程")
    if kind == "video" and spec["phase"] != "video":
        raise p.Blocked("请在视频阶段审片")

    def resolve(document, approved):
        if kind != "image" or approved["director_phase"] == "stills":
            return director_phase.selected_attempts(root, document, approved, selection, kind, contracts, partial=partial)
        # Current video routes already checked the original receipts, SHA, flow and frame windows.
        frozen = []
        for row in approved["shots"]:
            source = row["route"]["director_source"]
            if source["frames_id"] != approved["director_storyboard"]["frames_id"]:
                raise p.Blocked("首帧不属于已冻结的选片")
            frozen.append({"shot_id": row["shot_id"], "attempt_id": source["attempt_id"],
                           "artifact": {key: source[key] for key in ("path", "sha256")}})
        if selection != {str(t["shot_id"]): t["attempt_id"] for t in frozen}:
            raise p.Blocked("视频阶段仅可预演当前冻结的整套首帧")
        return frozen

    p._match(plan, pid)
    p._review(root, plan, "check")
    takes = resolve(project, plan)
    cursor = 0
    for row in plan["shots"]:
        t = row["route"]["timing"]
        if t["fps"] != 24 or t["start_frame"] != cursor or t["frames"] <= 0:
            raise p.Blocked("时间轴必须连续且为 24fps")
        cursor += t["frames"]
    if cursor > 3600 * 24:
        raise p.Blocked("超过一小时，请按集处理")

    def guard():
        # Re-read approvals, selected candidates and dependent audio before returning evidence.
        _, fresh, current = p._context(root, _reuse_asset_snapshot=True)
        p._match(current, pid)
        p._review(root, current, "check")
        if resolve(fresh, current) != takes:
            raise p.Blocked("选片凭据已改变，须重新核对")

    return root, project, plan, takes, cursor, guard


def animatic(project_dir, pid, selection):
    """Draft selected or already frozen stills. Reuse the same dialogue windows as delivery."""
    from .mouth_repair import _publish
    root, project, plan, takes, frames, guard = _selected(project_dir, pid, selection, "image")
    digest = p._sha(p._bytes({"schema": 1, "plan_id": pid, "takes": takes}))
    rel = f"output/production/animatics/{digest}/preview.mp4"
    if storage.checked(root, rel).exists():
        raise p.Blocked("该版本预览已存在：" + rel)
    with tempfile.TemporaryDirectory(dir=root, prefix=".animatic-") as folder:
        work = Path(folder)
        size = None
        for i, (row, cut) in enumerate(zip(plan["shots"], takes)):
            meta, data, _ = storage.image(root, cut["artifact"])
            w, h = meta["width"], meta["height"]
            if not size:
                # Even, aspect-correct review proxy; never changes production frame bytes.
                factor = min(1, 960 / max(w, h))
                size = (max(2, 2 * round(w * factor / 2)), max(2, 2 * round(h * factor / 2)))
            source = work / f"frame-{i}.png"
            with Image.open(BytesIO(data)) as image:
                image.convert("RGB").save(source)
            width, height = size
            scale = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                     f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")
            compose._ff(["-f", "image2", "-pattern_type", "none", "-loop", "1", "-framerate", "24",
                         "-i", source, "-vf", scale, "-frames:v", str(row["route"]["timing"]["frames"]),
                         "-an", "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-bf", "0",
                         "-pix_fmt", "yuv420p", "-video_track_timescale", "24000", work / f"part-{i}.mp4"])
        cuts = work / "cuts.list"
        cuts.write_text("".join(f"file part-{i}.mp4\nduration {r['route']['timing']['frames']/24:.9f}\n"
                                for i, r in enumerate(plan["shots"])), encoding="ascii")
        audio, mapping, sound, docs = compose._comic_audio_and_subtitles(root, project, plan, work, frames / 24)
        movie = work / "preview.mp4"
        compose._ff(["-f", "concat", "-safe", "1", "-i", cuts, *audio, "-map", "0:v:0", *mapping,
                     "-c:v", "copy", *(["-c:a", "aac"] if mapping else ["-an"]), "-movflags", "+faststart",
                     movie], timeout=max(180, frames // 8))
        compose._check_video(movie, frames, size, sound=sound)
        result = {"status": "preview", "plan_id": pid, "selection": selection, "frames": frames,
                  "fps": 24, "audio": "dialogue" if mapping else "silent", "path": rel,
                  "sha256": p._file_sha(movie), "formal_delivery": False}
        guard()
        for name, content in docs.items():
            if content:
                result["subtitles"] = rel.rsplit("/", 1)[0] + "/" + name
                storage.publish(root, result["subtitles"], content, guard=guard)
        _publish(root, rel, movie, guard, result["sha256"])
        return result


def _lips(root, plan, row, take, evidence):
    design = row.get("dialogue") or {}
    if design.get("mode") != "dialogue":
        if evidence is not None:
            raise p.Blocked("只对画内对白接受嘴部测量证据")
        return None
    candidate = {**take, "route_id": row["route"]["route_id"]}
    review = _dialogue_review_scope(plan, row, candidate)
    scope = review["lip_review_scope"]
    if evidence is None:
        evidence = {}
    if not isinstance(evidence, dict) or set(evidence) - {"roi", "observations", "mandarin"}:
        raise p.Blocked("按镜号提供 roi 或 observations")
    roi, samples = _normalize_lip_evidence(scope, evidence.get("roi"), evidence.get("observations"))
    box = {k: v for k, v in roi.items() if k != "video_sha256"} if roi else None
    audio = design["audio"]
    measured = inspect_lip_sync(root, take["artifact"], audio, speaker=scope["speaker"],
                                window={"duration": audio["duration_seconds"], "speech_windows": scope["windows"],
                                        "audio_start": audio["offset_seconds"]}, roi=box, observations=samples)
    if "mandarin" in evidence:
        from .lip_sync_qc.mandarin import compare_closures
        measured["mandarin"] = compare_closures(evidence["mandarin"], scope, row["shot"].get("narration"),
                                                row["route"]["timing"]["fps"],
                                                shot_frames=row["route"]["timing"]["frames"])
        for event in measured["mandarin"]["events"]:
            if event["flag"]:
                measured["findings"].append({"code": event["flag"], "index": event["index"],
                                             "message": "复核双唇音闭合位置与原声"})
    return {**measured, "lip_scope_id": review["lip_scope_id"], "speaker": scope["speaker"],
            "listeners": design.get("listeners", []), "manual_review_required": True}


def episode_qc(project_dir, pid, selection, mouth=None, *, partial=False):
    """Decode selected cuts, not the newest render. Return scene and episode findings."""
    root, project, plan, takes, total, guard = _selected(project_dir, pid, selection, "video", partial=partial)
    mouth = {} if mouth is None else mouth
    if not isinstance(mouth, dict) or set(mouth) - set(selection):
        raise p.Blocked("口型证据包含未知镜号")
    scenes = {sid: section["id"] for section in project["production"]["flow"].get("scenes", [])
              for sid in section["shot_ids"]}
    notes = plan.get("drama_review", {}).get("findings", [])
    axis = plan.get("camera_sequence_review", {}).get("findings", [])
    segments, counters, flagged = [], Counter(), set()
    previous = previous_route = None
    blocked = False
    by_shot = {take["shot_id"]: take for take in takes}
    reviewed_frames = 0
    gap = False
    for row in plan["shots"]:
        sid, shot = row["shot_id"], row["shot"]
        take = by_shot.get(sid)
        if take is None:
            gap = True
            previous = previous_route = None
            continue
        t = row["route"]["timing"]
        d = drama.parse(shot) or {}
        scene = scenes.get(sid) or shot.get("scene_id") or d.get("group") or "未分场"
        if gap or not segments or scene != segments[-1]["scene_id"]:
            segments.append({"scene_id": scene, "start_frame": t["start_frame"], "shots": [], "flags": 0})
            previous = previous_route = None
        gap = False
        reviewed_frames += t["frames"]
        segment = segments[-1]
        segment["end_frame"] = t["end_frame"]
        camera = row["route"].get("director_camera", {}).get("camera", {})
        qc = {**(project["production"].get("qc") or {}), **((shot.get("production") or {}).get("qc") or {})}
        visual = inspect_video_continuity(root, take["artifact"], previous=previous,
                                          edit_route=row["route"], previous_route=previous_route,
                                          camera_intent=camera.get("movement"), expect_static=qc.get("expect_static") is True,
                                          expected_cut=d.get("expected_cut", False))
        previous, previous_route = take["artifact"], row["route"]
        lips = _lips(root, plan, row, take, mouth.get(str(sid)))
        flags = [v["code"] for v in notes if v["shot_id"] == sid]
        flags.extend(v["code"] for v in axis if v["shot_ids"][-1] == sid and v["severity"] == "warning")
        flags.extend(v["code"] for v in visual.get("findings", []))
        if lips:
            flags.extend(v["code"] for v in lips["findings"] if v["code"] != "no_clear_timing_flag")
            if lips["listeners"]:
                flags.append("check_silent_listeners")
        if (visual["status"] == "blocked" or visual.get("transition", {}).get("status") == "blocked"
                or lips and lips["status"] == "blocked"):
            blocked = True
            flags.append("measurement_blocked")
        if len(segment["shots"]) >= 2 and all(
                prev["frames"] == t["frames"] for prev in segment["shots"][-2:]):
            flags.append("check_equal_cut_rhythm")
        if flags:
            flagged.add(sid)
        segment["flags"] += len(flags)
        counters.update(flags)
        segment["shots"].append({"shot_id": sid, "attempt_id": take["attempt_id"], "frames": t["frames"],
                                 "start_frame": t["start_frame"], "visual": visual, "lip_sync": lips, "flags": flags})
    guard()
    pending = [row["shot_id"] for row in plan["shots"] if row["shot_id"] not in by_shot]
    coverage = {"reviewed_shot_ids": sorted(by_shot), "pending_shot_ids": pending,
                "reviewed_frames": reviewed_frames, "total_frames": total, "complete": not pending}
    report = {"status": "blocked" if blocked else "needs_review", "plan_id": pid, "selection": selection,
              "coverage": coverage,
              "frames": total, "fps": 24, "scenes": segments, "flag_counts": dict(counters),
              "review_shot_ids": sorted(flagged), "manual_review_required": True,
              "scope": "partial-selected-clips-before-mix" if pending else "selected-clips-before-mix",
              "identity_verified": False, "phonemes_verified": False}
    return {**report, "report_id": p._sha(p._bytes(report))}
