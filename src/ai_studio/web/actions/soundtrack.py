"""Explicit local audio assets and cue-draft actions."""
from __future__ import annotations

from copy import deepcopy

from ai_studio.core.asset_tasks.ledger import storage

from .project import assert_revision, write_project
from ai_studio.web.reads.music import audio_input


def execute(root, project, raw, action):
    from ai_studio.core import soundtrack

    def guard():
        assert_revision(root, action["revision"])

    kind = action["type"]
    if kind == "soundtrack_import_asset":
        storage.fail(action["authorized"] is True and type(action["series"]) is bool,
                     "导入前必须确认当前音频使用权")
        expected = storage.ident(action["sha256"], 64, "source audio SHA-256")
        if action["series"]:
            from ai_studio.web.reads.series_audio import source as series_source
            source = series_source(root, action["path"])
        else:
            source = audio_input(root, action["path"])
        storage.fail(source["sha256"] == expected, "来源音频摘要已发生变化")
        return soundtrack.import_asset(root, action["asset_id"], source["relpath"], expected,
                                       authorized=True, series=action["series"], guard=guard)
    if kind == "soundtrack_import_candidate":
        storage.fail(action["authorized"] is True, "导入前必须确认候选使用权")
        cid = storage.ident(action["candidate_id"], 32, "candidate ID")
        digest = storage.ident(action["sha256"], 64, "candidate SHA-256")
        return soundtrack.import_candidate(root, action["asset_id"], cid, digest, authorized=True, guard=guard)
    if kind == "soundtrack_approve_asset":
        digest = storage.ident(action["sha256"], 64, "audio asset SHA-256")
        return soundtrack.approve_asset(root, action["asset_id"], digest, guard=guard)
    if kind == "soundtrack_approve":
        ident = storage.ident(action["plan_id"], 64, "soundtrack plan ID")
        return soundtrack.approve(root, ident, guard=guard)
    if kind == "edit_soundtrack":
        draft = action["settings"]
        keys = {"enabled", "duck_db", "dialogue_gain_db", "master_gain_db", "cues"}
        storage.fail(isinstance(draft, dict) and set(draft) == keys and type(draft["enabled"]) is bool,
                     "配乐草稿必须明确包含启用状态、增益与 Cue 列表")
        proposed = deepcopy(project)
        produ = proposed.get("production")
        storage.fail(isinstance(produ, dict) and produ.get("enabled") is True,
                     "先接入统一导演台")
        produ["soundtrack"] = draft
        soundtrack.validate_edit(root, proposed)
        return write_project(root, project, proposed, raw, action["revision"])
    raise ValueError("不支持的声音设计操作")


def mix_job(root, action):
    from ai_studio.core import soundtrack
    from ai_studio.web.jobs.actions import _verify_boundary

    def guard():
        _verify_boundary(root, action)

    guard()
    return soundtrack.mix(root, action["plan_id"], guard=guard)
