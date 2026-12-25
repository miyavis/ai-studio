"""Narrow music and timed editorial writes, reusing native ledgers and project CAS."""
from __future__ import annotations

from copy import deepcopy

from ai_studio.core.asset_tasks.ledger import storage

from .project import ActionConflict, assert_revision, write_project
from ai_studio.web.reads.music import audio_input

MODES = {"song", "instrumental", "sfx"}


def _text_enum(value, values, message):
    if not isinstance(value, str) or value not in values:
        raise ValueError(message)
    return value


def _track_key(track):
    return tuple(track.get(key) for key in ("candidate_id", "approval_id", "relpath", "sha256", "duration"))


def _timeline_edit(root, project, raw, action):
    from ai_studio.core.music import selected_track
    from ai_studio.core.music_timeline import compile_timeline, is_music_timeline

    storage.fail(is_music_timeline(project), "请先通过导演台初始化音乐时间轴")
    fields = action["fields"]
    required = {"markers", "phrases", "captions", "sections"}
    storage.fail(isinstance(fields, dict) and required <= fields.keys() <= required | {"shot_durations", "remove_legacy_audio_mirrors"},
                 "仅允许编辑当前项目的标记、乐句、字幕、章节和镜长")
    storage.fail(all(isinstance(fields[key], list) for key in required), "时间轴栏目必须为列表")
    expected_lock = storage.ident(action["approval_id"], 32, "music approval ID")
    track = selected_track(root)
    if track["approval_id"] != expected_lock:
        raise ActionConflict("锁定的歌曲已变化，请重新核对时间轴")
    proposed = deepcopy(project)
    production = proposed["production"]
    storage.fail(isinstance(production.get("flow"), dict), "请先配置正式 MV 流程")
    production["timeline"].update({key: fields[key] for key in ("markers", "phrases", "captions")})
    production["flow"]["sections"] = fields["sections"]
    remove = fields.get("remove_legacy_audio_mirrors", False)
    storage.fail(type(remove) is bool, "移除旧音轨镜像必须明确确认")
    if remove:
        production["flow"].pop("audio", None)
        if isinstance(proposed.get("music"), dict):
            proposed["music"].pop("source_file", None)
    if "shot_durations" in fields:
        durations = fields["shot_durations"]
        shots = proposed.get("shots", [])
        by_id = {str(row["shot_id"]): row for row in shots}
        storage.fail(isinstance(durations, dict) and len(by_id) == len(shots) and durations.keys() <= by_id.keys(),
                     "只能调整当前项目中已有镜头的时长")
        for sid, duration in durations.items():
            by_id[sid]["duration"] = duration
    compile_timeline(proposed, track)

    def before_replace():
        if _track_key(selected_track(root)) != _track_key(track):
            raise ActionConflict("时间轴写入前锁定的歌曲已变化")

    return write_project(root, project, proposed, raw, action["revision"], before_replace=before_replace)


def _edit_recipe(root, project, raw, action):
    from ai_studio.core.music.config import intent

    fields = action["fields"]
    allowed = {"lyrics", "tags", "tags_extra", "duration", "bpm", "keyscale", "language", "timesignature", "lora"}
    storage.fail(isinstance(fields, dict) and fields.keys() <= allowed and fields,
                 "仅允许编辑已有音乐创作字段")
    proposed = deepcopy(project)
    old = proposed.setdefault("music", {})
    storage.fail(isinstance(old, dict), "music 配置不是对象，不能自动覆盖")
    old.update(fields)
    if fields.get("lora", False) is None:
        old.pop("lora", None)
    intent(proposed, action["route_id"], _text_enum(action["mode"], MODES, "不支持的音频用途"))
    return write_project(root, project, proposed, raw, action["revision"])


def execute(root, project, raw, action):
    kind = action["type"]
    def guard():
        assert_revision(root, action["revision"])

    if kind == "music_import":
        from ai_studio.core.music import import_audio

        storage.fail(action["authorized"] is True, "仅可导入你拥有使用授权的音乐或声音素材")
        mode = _text_enum(action["mode"], MODES, "不支持的音频用途")
        expected = storage.ident(action["sha256"], 64, "audio SHA-256")
        source = audio_input(root, action["path"])
        if source["sha256"] != expected:
            raise ActionConflict("选中的音频文件已变化，请重新试听并确认")
        return import_audio(root, source["relpath"], expected, authorized=True, mode=mode, guard=guard)
    if kind == "music_abandon":
        from ai_studio.core.music import abandon

        cid = storage.ident(action["candidate_id"], 32, "candidate ID")
        fingerprint = storage.ident(action["pending_sha256"], 64, "pending dispatch SHA-256")
        reason = action["reason"]
        storage.fail(action["checked_queue_history"] is True and isinstance(reason, str)
                     and 0 < len(reason.strip()) <= 300 and reason.strip().isprintable(),
                     "必须先人工核对原队列/历史，并写明本地结束原因")
        return abandon(root, cid, fingerprint, checked_queue_history=True, reason=reason.strip(), guard=guard)
    if kind == "music_approve":
        from ai_studio.core.music import approve

        candidate_id = storage.ident(action["candidate_id"], 32, "candidate ID")
        digest = storage.ident(action["sha256"], 64, "audio SHA-256")
        expected = action["expected_approval_id"]
        if expected is not None:
            storage.ident(expected, 32, "music approval ID")
        replace = action["replace"]
        storage.fail(type(replace) is bool and replace == (expected is not None), "更换歌曲必须明确绑定当前定稿")
        return approve(root, candidate_id, digest, replace=replace, expected_approval_id=expected, guard=guard)
    if kind == "music_timeline_approve":
        from ai_studio.core.music_timeline import approve_timeline

        timeline_id = storage.ident(action["timeline_id"], 64, "timeline ID")
        guard()
        return approve_timeline(root, timeline_id)
    if kind == "edit_music_timeline":
        return _timeline_edit(root, project, raw, action)
    if kind == "edit_music_recipe":
        return _edit_recipe(root, project, raw, action)
    raise ValueError("不支持的音乐或时间轴操作")
