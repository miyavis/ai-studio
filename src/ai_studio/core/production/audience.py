"""Read-only editorial review cues. Never creates a production or QA record."""
from __future__ import annotations

from hashlib import sha256
from itertools import groupby
from math import isfinite

from ai_studio.core.asset_tasks.gate import load_project
from ai_studio.core.comfy.h3_grid import director_render_frames, uses_director_h3_timing
from ai_studio.core.director.drama import parse as parse_drama
from .audience_audio import analyze_audio
from .visual_route.shots import _timing


_FOCUS = {
    "comic": ("首镜能否看出人物想要什么、遇到什么阻力？", "最后一次选择改变了什么，下一集还想知道什么？"),
    "mv": ("前奏建立的意象与歌曲情绪有什么联系？", "尾奏重现意象时，人物关系或情绪有何变化？"),
    "short": ("第一眼能否找到主体，看到引发变化的动作？", "最后的微动是否落稳，环境声和余韵有没有被截断？"),
}


def _cuts(project, prod, shots):
    # Match production rounding at each cumulative edit boundary.
    for shot in shots:
        timing = _timing(project, shot, prod, {})
        fps = timing["fps"]
        row = {"shot_id": shot["shot_id"], "start_frame": timing["start_frame"],
               "end_frame": timing["end_frame"], "edit_frames": timing["frames"],
               "start": timing["start_frame"] / fps, "end": timing["end_frame"] / fps,
               "markers": timing["markers"]}
        if uses_director_h3_timing(project) and fps == 24 and timing["frames"] <= 360:
            row["estimated_render_frames"] = director_render_frames(timing["frames"])
        yield row


def _dialogue_gaps(shots, cuts):
    spans = []
    for shot, cut in zip(shots, cuts):
        settings = shot.get("production") or {}
        if not isinstance(settings, dict) or not isinstance(settings.get("dialogue", {}), dict):
            raise ValueError("无效的镜头对白配置")
        dialogue = settings.get("dialogue", {})
        windows = dialogue.get("windows", [])
        if not windows and (shot.get("narration") or dialogue.get("speaker")):
            return None
        for window in windows:
            a, b = window["start_seconds"], window["end_seconds"]
            if not (type(a) in (int, float) and type(b) in (int, float)
                    and isfinite(b) and 0 <= a < b <= cut["end"] - cut["start"] + 1e-6):
                raise ValueError("对白窗超出分镜剪辑范围")
            spans.append((cut["start"] + a, cut["start"] + b))
    if not spans:
        return None
    cursor = 0
    gaps = []
    for start, end in sorted(spans) + [(cuts[-1]["end"], cuts[-1]["end"])]:
        if start - cursor >= 10:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    return gaps


def _performance_notes(kind, shot, cut, fps, note):
    """Use edit time, never model padding. Simultaneous reactions share a beat."""
    try:
        drama = parse_drama(shot)
    except ValueError:
        # Drafts may be incomplete. Structural validation belongs to planning.
        return
    if not drama or not drama["beats"]:
        return
    beats = drama["beats"]
    frames = cut["edit_frames"]
    if len(beats) > 1 and frames < len(beats) * fps:
        note("dense_beats", cut["start"], cut["end"],
             f"{frames} 帧内安排 {len(beats)} 段主动作。复看观众能否看清关键变化，刻意快切可保留。")
    if kind != "comic" or not beats[-1].get("also"):
        return
    dialogue = shot["production"].get("dialogue")
    windows = dialogue.get("windows") if isinstance(dialogue, dict) else None
    if not isinstance(windows, list) or not windows:
        return
    ends = [w.get("end_seconds") for w in windows if isinstance(w, dict)]
    if len(ends) != len(windows) or not all(
        type(t) in (int, float) and 0 < t <= frames / fps + 1e-6 for t in ends
    ):
        return
    tail = max(0, frames / fps - max(ends))
    if tail < 0.5:
        note("reaction_tail", cut["start"], cut["end"],
             f"最后对白窗后剩 {tail:.2f} 秒。复看听者是否已在对白中完成反应，或由下一镜承接。")


def _locate(kind, shots, cuts, audio, fps):
    findings = []

    def note(code, a, b, action):
        ids = [c["shot_id"] for c in cuts if c["end"] > a and c["start"] < b]
        findings.append({"code": code, "start": round(a, 3), "end": round(b, 3),
                         "shot_ids": ids, "review": action, "rule_level": "craft_default"})

    for shot, cut in zip(shots, cuts):
        _performance_notes(kind, shot, cut, fps, note)
    first, last = _FOCUS[kind]
    note("opening", 0, cuts[0]["end"], first)
    note("ending", cuts[-1]["start"], cuts[-1]["end"], last)
    for _, group in groupby(cuts, key=lambda c: c["edit_frames"]):
        run = list(group)
        if len(run) >= 4:
            note("equal_cuts", run[0]["start"], run[-1]["end"], {
                "comic": "连续等长。试在动作或听者反应处提前切，给关键选择多留一拍。",
                "mv": "连续等长。比较乐句起伏和画面重音，有意的律动可保留。",
                "short": "连续等长。检查动作落点与留白，平静段不必刻意加快。",
            }[kind])
    if kind == "comic":
        gaps = _dialogue_gaps(shots, cuts)
        if gaps is None:
            note("unknown_dialogue", 0, cuts[-1]["end"], "没有完整对白窗，不能推断对白间隔。")
        for start, end in gaps or []:
            note("dialogue_gap", start, end, "对白窗间隔较长。核对表演、线索和环境声能否推进剧情，不能据此判定静音。")
        for scene, rows in groupby(zip(shots, cuts), key=lambda pair: pair[0].get("scene_id")):
            run = list(rows)
            if scene and len(run) >= 5:
                note("same_scene", run[0][1]["start"], run[-1][1]["end"],
                     "连续同场。检查视线、景别、空间调度和反应是否变化，场景相同不代表画面重复。")
    elif kind == "mv":
        for cut in cuts:
            for marker in cut["markers"]:
                if marker["offset_frame"] and min(marker["offset_frame"],
                        cut["edit_frames"] - marker["offset_frame"]) >= fps / 2:
                    note("inside_cue", cut["start"], cut["end"],
                         f"镜内音乐标记 {marker['label']} @ {marker['frame']/fps:.3f}s。核对表演、光线或运镜是否承接，允许跨拍。")
        if not any(c["markers"] for c in cuts):
            note("no_markers", 0, cuts[-1]["end"], "无音乐标记，按实际录音核听乐句，不从设定 BPM 推断切点。")
    else:
        for prev, curr in zip(cuts, cuts[1:]):
            note("transition", max(prev["start"], curr["start"] - .5),
                 min(curr["end"], curr["start"] + .5), "复看切点两侧的主体位置、运动方向、光色和环境声是否自然延续。")
    for interval in audio["intervals"]:
        note("quiet", interval["start"], interval["end"], "核听低音量段的起落，区分有意静默、底噪断层和意外断音。")
    return sorted(findings, key=lambda item: item["start"])


def review(project_dir, export_id=None):
    root, project, raw = load_project(project_dir)
    prod = project.get("production", {})
    if not isinstance(prod, dict) or prod.get("kind", project.get("type")) not in ("comic", "mv"):
        raise ValueError("需要漫剧、MV 或小短片工程")
    kind = prod.get("kind", project.get("type"))
    if kind == "mv" and root.parent.name == "short":
        kind = "short"
    shots = project.get("shots")
    if not isinstance(shots, list) or not 1 <= len(shots) <= 1000 or not all(isinstance(s, dict) for s in shots):
        raise ValueError("需要 1 至 1000 个有效分镜")
    cuts = list(_cuts(project, prod, shots))
    shots = sorted(shots, key=lambda s: s["shot_id"])
    cuts.sort(key=lambda c: c["shot_id"])
    fps = prod.get("fps", project.get("fps", 24))
    source = {"project_sha256": sha256(raw).hexdigest()}
    audio = {"status": "not_requested", "intervals": []}
    if export_id is not None:
        from ai_studio.core.postprocess.evidence import export_record, fingerprint
        from .director_phase import _approved_review
        record = export_record(root, export_id)
        plan = _approved_review(root, record["production_plan_id"])
        if (source["project_sha256"] != plan["project_sha256"] or fps != record["fps"]
                or record["cuts"] != [{k: c[k] for k in ("shot_id", "start_frame", "end_frame")} for c in cuts]):
            raise ValueError("指定母版与当前工程或剪辑帧窗不一致，不能混用")
        source.update({k: record[k] for k in ("export_id", "relpath", "sha256")})
        for cut, row in zip(cuts, plan["shots"]):
            cut.pop("estimated_render_frames", None)
            cut["planned_render_frames"] = row["route"].get("render_frames")
        audio = analyze_audio(root / record["relpath"], duration=record["frames"] / fps)
        if fingerprint(root, record["relpath"]) != record["sha256"] or load_project(root)[2] != raw:
            raise ValueError("审片期间母版或工程已改变，请重新检查")
    return {"status": "advisory", "category": kind, "source": source, "fps": fps,
            "cuts": cuts, "audio": audio, "findings": _locate(kind, shots, cuts, audio, fps),
            "next": "独立首看整片后再按时间码复审。仅供定位，未登记任何 GO。"}
