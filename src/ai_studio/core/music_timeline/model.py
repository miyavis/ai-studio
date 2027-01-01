"""Compile one authored MV timeline into checked half-open delivery frame windows."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from decimal import Decimal, ROUND_HALF_UP

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.comfy.h3_grid import DIRECTOR_MIN_EDIT_SECONDS, H3_MAX_FRAMES, uses_director_h3_timing


_MAX_SECONDS = 86400
_MAX_SHOTS = 2048
_MAX_MARKERS = 10000
_MAX_CAPTIONS = 4096
_DIRECTOR_FPS = 24
_MARKER_KINDS = {"beat", "bar", "phrase", "cue"}


class TimelineError(ValueError):
    """The requested editorial data cannot be used for production."""


def _need(ok, message):
    if not ok:
        raise TimelineError(message)


def is_music_timeline(project):
    prod = project.get("production") if isinstance(project, dict) else None
    timeline = prod.get("timeline") if isinstance(prod, dict) else None
    return isinstance(timeline, dict) and timeline.get("mode") == "music"


def _object(value, label, fields=None):
    _need(isinstance(value, dict) and (fields is None or not set(value) - fields),
          f"无效的 {label} 对象或字段")
    return value


def _rows(value, label, limit, *, required=False):
    _need(isinstance(value, list) and len(value) <= limit and (not required or value),
          f"{label} 需要{'非空' if required else ''}列表且最多 {limit} 项")
    return value


def _text(value, label, limit=160):
    _need(isinstance(value, str) and 0 < len(value) <= limit and value.strip()
          and value.isprintable(), f"{label} 需要非空的单行文本（最多 {limit} 字）")
    return value.strip()


def _seconds(value, label, *, positive=False):
    _need(type(value) in (int, float) and 0 <= value <= _MAX_SECONDS
          and (not positive or value > 0), f"{label} 需要有效的秒数")
    # The director first converts durations to float, then uses Decimal/half-up.
    return Decimal(str(float(value)))


def _ticks(time, frequency):
    return int((time * frequency).to_integral_value(rounding=ROUND_HALF_UP))


def _window(begin, end, fps):
    return {"start_frame": begin, "end_frame": end, "frames": end - begin,
            "start_seconds": begin / fps, "end_seconds": end / fps,
            "duration": (end - begin) / fps}


def _audio(track, project, flow):
    row = _object(track, "音乐定稿")
    selected = {key: storage.ident(row.get(key), size, key)
                for key, size in (("candidate_id", 32), ("approval_id", 32), ("sha256", 64))}
    _need(row.get("mode") in ("song", "instrumental"), "MV 只能使用已定稿歌曲或器乐音轨")
    length = _seconds(row.get("duration"), "已定稿音轨时长", positive=True)
    selected.update(relpath=storage.relative(row.get("relpath")), duration=float(length),
                    route_id=_text(row.get("route_id"), "route_id"), mode=row["mode"])

    # Old projects may mirror an existing soundtrack in flow.audio /
    # music.source_file. These aliases must agree, and cannot supersede the
    # music ledger, audio edit or selected revision.
    if "audio" in flow:
        fields = {"path", "sha256", "approved", "offset_seconds", "duration_seconds"}
        mirror = _object(flow["audio"], "旧 flow.audio 音轨镜像", fields)
        _need(set(mirror) == fields and mirror["approved"] is True,
              "旧 flow.audio 必须具备完整且明确批准的音轨记录")
        _need(_seconds(mirror["offset_seconds"], "flow.audio.offset_seconds") == 0,
              "旧 flow.audio 非零音轨起点不能静默丢弃；请先明确导入并批准实际剪辑音轨")
        _need(storage.relative(mirror["path"]) == selected["relpath"]
              and mirror["sha256"] == selected["sha256"]
              and _seconds(mirror["duration_seconds"], "flow.audio.duration_seconds") == length,
              "旧 flow.audio 与当前定稿或完整时长不一致；移除镜像或显式同步后再规划")
    music = _object(project.get("music", {}), "music")
    if "source_file" in music:
        _need(storage.relative(music["source_file"]) == selected["relpath"],
              "旧 music.source_file 与当前定稿不一致；移除镜像或显式同步后再规划")
    return selected, length


def _shots(project, fps, total_frames):
    shots = _rows(project.get("shots"), "shots", _MAX_SHOTS, required=True)
    shots = [_object(shot, "镜头") for shot in shots]
    ids = [shot.get("shot_id") for shot in shots]
    _need(all(type(sid) is int and 0 < sid < 2 ** 63 for sid in ids)
          and len(set(ids)) == len(ids), "镜号必须为唯一的正整数")
    time = Decimal(0)
    windows, draft = [], []
    minimum = DIRECTOR_MIN_EDIT_SECONDS if uses_director_h3_timing(project) else 4
    for shot in sorted(shots, key=lambda row: row["shot_id"]):
        sid = shot["shot_id"]
        duration = _seconds(shot.get("duration"), f"镜头 {sid} 时长", positive=True)
        _need(minimum <= duration <= 15, f"镜头 {sid} 的 H3 导演剪辑时槽须在 {minimum:g}～15 秒")
        begin = _ticks(time, fps)
        time += duration
        end = _ticks(time, fps)
        _need(fps * minimum <= end - begin <= min(H3_MAX_FRAMES, fps * 15),
              f"镜头 {sid} 的帧时槽超出此帧率的 H3 剪辑范围")
        windows.append({"shot_id": sid, **_window(begin, end, fps)})
        draft.append({"shot_id": sid, "duration_seconds": float(duration)})
    _need(windows[-1]["end_frame"] == total_frames,
          "镜头总时长与定稿不在同一末帧；先调整分镜时槽，不自动补齐或变速")
    return windows, draft, time


def _intervals(source, label, fps, total_frames, *, cover=False):
    windows, draft = [], []
    seen = set()
    previous = Decimal(0)
    for value in _rows(source, label, _MAX_SHOTS, required=cover):
        row = _object(value, label, {"id", "label", "start_seconds", "end_seconds"})
        iid = _text(row.get("id"), f"{label} ID")
        title = _text(row.get("label", iid), f"{label} 标题")
        begin = _seconds(row.get("start_seconds"), f"{label} 起秒")
        end = _seconds(row.get("end_seconds"), f"{label} 止秒", positive=True)
        first, last = _ticks(begin, fps), _ticks(end, fps)
        _need(iid not in seen and begin < end and first < last <= total_frames,
              f"{label} ID 重复、区间为空或超出时间轴")
        _need((begin == previous if cover else begin >= previous),
              f"{label} 区间需要顺序、无重叠{'、无缝覆盖' if cover else ''}")
        seen.add(iid)
        previous = end
        windows.append({"id": iid, "label": title, **_window(first, last, fps)})
        draft.append({"id": iid, "label": title, "start_seconds": float(begin),
                      "end_seconds": float(end)})
    if cover:
        _need(windows[-1]["end_frame"] == total_frames,
              f"{label} 必须覆盖定稿音轨的完整帧时间轴")
    return windows, draft


def _markers(source, fps, total_frames, source_duration):
    result = []
    for value in _rows(source, "节拍标记", _MAX_MARKERS):
        row = _object(value, "节拍标记", {"time", "label", "kind"})
        time = _seconds(row.get("time"), "标记秒数")
        at = _ticks(time, fps)
        label = _text(row.get("label"), "标记标题")
        kind = row.get("kind", "cue")
        _need(isinstance(kind, str) and kind in _MARKER_KINDS, "标记类型须为 beat/bar/phrase/cue")
        _need(time < source_duration and 0 <= at < total_frames,
              "标记必须位于时间轴之内（末帧右开，不在尾端添加标记）")
        result.append({"time": float(time), "frame": at, "label": label, "kind": kind})
    result.sort(key=lambda row: (row["time"], row["kind"], row["label"]))
    return result


def _captions(source, source_duration):
    previous = Decimal(0)
    result = []
    for value in _rows(source, "字幕", _MAX_CAPTIONS):
        row = _object(value, "字幕", {"start_seconds", "end_seconds", "text"})
        begin = _seconds(row.get("start_seconds"), "字幕起秒")
        end = _seconds(row.get("end_seconds"), "字幕止秒", positive=True)
        first, last = _ticks(begin, 1000), _ticks(end, 1000)
        _need(previous <= begin < end <= source_duration and first < last,
              "字幕需要顺序、非空、无重叠且时刻不超出原音轨")
        result.append({"start_seconds": float(begin), "end_seconds": float(end),
                       "start_ms": first, "end_ms": last, "text": _text(row.get("text"), "字幕文字", 512)})
        previous = end
    return result


def _cross_reference(shots, rows, field):
    starts, ends = [r["start_frame"] for r in rows], [r["end_frame"] for r in rows]
    for shot in shots:
        first = bisect_right(ends, shot["start_frame"])
        last = bisect_left(starts, shot["end_frame"])
        shot[field] = [r["id"] for r in rows[first:last]]
    starts, ends = [r["start_frame"] for r in shots], [r["end_frame"] for r in shots]
    for row in rows:
        first = bisect_right(ends, row["start_frame"])
        last = bisect_left(starts, row["end_frame"])
        row["shot_ids"] = [r["shot_id"] for r in shots[first:last]]


def compile_timeline(project, track):
    """Pure validation; track must come from verified current music selection on disk."""
    _need(is_music_timeline(project), "请显式设置 production.timeline.mode 为 music")
    prod = _object(project["production"], "production")
    _need(prod.get("enabled") is True and prod.get("kind") == "mv",
          "音乐分镜要求 production.enabled=true 且 kind=mv")
    timeline = _object(prod["timeline"], "production.timeline",
                       {"mode", "markers", "phrases", "captions"})
    flow = _object(prod.get("flow"), "production.flow", {"enabled", "mode", "sections", "audio"})
    _need(flow.get("enabled") is True and flow.get("mode") == "mv",
          "音乐分镜要求 production.flow.enabled=true 且 mode=mv")
    audio, source_duration = _audio(track, project, flow)
    fps = prod.get("fps", project.get("fps", _DIRECTOR_FPS))
    _need(type(fps) is int and fps == _DIRECTOR_FPS, "当前 MV 导演时基仅支持 24fps")
    total_frames = _ticks(source_duration, fps)
    shots, shot_draft, draft_duration = _shots(project, fps, total_frames)
    # The optional last-frame quantization is explicit. A different authored
    # duration, even if both numbers round to the same frame on opposite sides
    # of its center, cannot silently introduce a larger than half-frame drift.
    _need(abs((draft_duration - source_duration) * fps) <= Decimal("0.5"),
          "镜头原始时长与实际音轨相差超过半帧")
    sections, section_draft = _intervals(flow.get("sections"), "歌曲段落", fps, total_frames, cover=True)
    _need(abs((_seconds(section_draft[-1]["end_seconds"], "末段止秒") - source_duration) * fps)
          <= Decimal("0.5"), "歌曲段落与实际音轨相差超过半帧")
    phrases, phrase_draft = _intervals(timeline.get("phrases", []), "乐句", fps, total_frames)
    _need(all(_seconds(r["end_seconds"], "乐句止秒") <= source_duration for r in phrase_draft),
          "乐句超出实际音轨")
    markers = _markers(timeline.get("markers", []), fps, total_frames, source_duration)
    captions = _captions(timeline.get("captions", []), source_duration)
    _cross_reference(shots, sections, "section_ids")
    _cross_reference(shots, phrases, "phrase_ids")
    editorial = {"fps": fps, "shots": shot_draft, "sections": section_draft,
                 "phrases": phrase_draft, "markers": markers, "captions": captions}
    # Bind authored inputs, even when a change still rounds to the same frame.
    editorial_revision = storage.sha(storage.encoded(editorial))
    delta = float(Decimal(total_frames) / fps - source_duration)
    result = {"schema_version": 1, "editorial_revision": editorial_revision,
              "audio": audio, "fps": fps, "total_frames": total_frames,
              "duration_seconds": total_frames / fps, "frame_quantization_seconds": delta,
              "timing_basis": "authored-seconds-and-verified-selected-track-half-up",
              "shots": shots, "sections": sections, "phrases": phrases, "markers": markers,
              "captions": captions}
    return {**result, "timeline_id": storage.sha(storage.encoded(result))}
