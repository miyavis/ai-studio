"""Explicit dialogue preparation/import/approval for the unified director.

Prepare a pinned native local graph; manual v1 import remains GET-only.
Persistent v2 submission/recovery is implemented in director_voice_jobs.
"""
from __future__ import annotations

import copy
from contextlib import contextmanager
from pathlib import Path

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.comfy.h3_grid import DIRECTOR_MIN_EDIT_SECONDS, uses_director_h3_timing
from ai_studio.core.director.dialogue import normalize_dialogue, _verify_audio
from ai_studio.core.music import comfy_api, storage as audio_store
from ai_studio.core.music.graphs import validate_live
from ai_studio.core.production.director_phase import settings, _replace_project
from . import director_voice_graph as voice_graph
from .director_init import _read, _single, _parse, _PROJECT_CLAIM, _REGISTRY_CLAIM

_BASE = "output/tts/director"
_MAX_DOC = 2 << 20
_MAX_PROJECT = 8 << 20
_MAX_AUDIO = 32 << 20


def _context(project_dir, sid):
    root = storage.root_path(project_dir)
    raw = _read(root, "project.json", _MAX_PROJECT)
    project = _parse(raw)
    spec = settings(project)
    storage.fail(spec is not None and spec["phase"] == "stills"
                 and project["production"]["kind"] == "comic",
                 "对白准备只允许已初始化的动画导演首帧阶段")
    storage.fail(type(sid) is int and sid > 0, "无效镜号")
    shots = project.get("shots")
    storage.fail(isinstance(shots, list), "需要作者分镜")
    rows = [s for s in shots if isinstance(s, dict) and s.get("shot_id") == sid]
    storage.fail(len(rows) == 1 and type(rows[0]["shot_id"]) is int, "镜号必须唯一")
    shot = rows[0]
    prod = shot.get("production")
    draft = prod.get("dialogue") if isinstance(prod, dict) else None
    storage.fail(isinstance(draft, dict) and set(draft) <= {"mode", "speaker", "mouth_visible", "audio", "windows"}
                 and draft.get("mode") in ("dialogue", "voiceover")
                 and draft.get("mouth_visible") is (draft.get("mode") == "dialogue"),
                 "请先明确本镜 production.dialogue 的 dialogue/voiceover、speaker、mouth_visible；不生成演唱")
    speaker = voice_graph.text(draft.get("speaker"), "speaker", 160)
    storage.fail(speaker == draft["speaker"], "speaker 不能包含首尾留白")
    cast = shot.get("cast", [])
    if draft["mode"] == "dialogue":
        storage.fail(isinstance(cast, list) and speaker in cast and shot.get("no_anchor") is not True,
                     "画内对白 speaker 必须是本镜可见 cast")
    voice_graph.text(shot.get("narration"), "narration")
    length = shot.get("duration")
    minimum = DIRECTOR_MIN_EDIT_SECONDS if uses_director_h3_timing(project) else 4
    storage.fail(type(length) in (int, float) and minimum <= length <= 15, f"对白镜头时长须在 {minimum}～15 秒")
    return root, raw, project, shot, draft


def _speech_intent(project, shot):
    """Scope candidate identity to relevant authoring, not other shots' approvals.

    Approval timing/windows are separately bound by the actual approval record;
    changes to text, visible speaker, voice selection or shot duration stale it.
    """
    draft = shot["production"]["dialogue"]
    speaker = draft["speaker"]
    voices = {}
    for key in ("voice_design", "voice_presets"):
        value = project.get(key)
        voices[key] = value.get(speaker) if isinstance(value, dict) else None
    return audio_store.sha_object({
        "shot_id": shot["shot_id"],
        "narration": shot.get("narration"), "speaker": shot.get("speaker"),
        "emotion": shot.get("emotion"), "duration": shot.get("duration"),
        "cast": shot.get("cast", []), "lip_sync": shot.get("lip_sync"),
        "no_anchor": shot.get("no_anchor"),
        "dialogue": {key: draft.get(key) for key in ("mode", "speaker", "mouth_visible")},
        "voice": voices, "voice_seed": project.get("voice_seed", 880000),
        "tts_enabled": project.get("tts_enabled", True),
        "tts_engine": project.get("tts_engine", "qwen3"),
    })


def _check_revision(raw, wanted):
    storage.ident(wanted, 64, "project revision")
    storage.fail(storage.sha(raw) == wanted, "工程已发生变化，请重新预览配音")


def _base(ident):
    return f"{_BASE}/records/{storage.ident(ident,64,'voice ID')}"


def _document(root, rel):
    _single(root, rel)
    return storage.document(root, rel)


@contextmanager
def _claim(root):
    for name in (_PROJECT_CLAIM, _REGISTRY_CLAIM):
        _single(root, name + "/claim.lock")
    with storage.claim(root, _PROJECT_CLAIM, create=True) as idle:
        storage.fail(idle, "工作台有作业或编辑正在运行")
        with storage.claim(root, _REGISTRY_CLAIM, create=True) as acquired:
            storage.fail(acquired, "已有工程登记操作")
            yield


def _guard(root, raw):
    storage.fail(_read(root, "project.json", _MAX_PROJECT) == raw, "工程已改变，拒绝发布旧对白证据")


def _publish(root, rel, data, guard):
    _single(root, rel)
    storage.publish(root, rel, data, guard=guard)


def _compile(project_dir, sid, model_dir, mode, seed, attempt_nonce=None):
    root, raw, project, shot, draft = _context(project_dir, sid)
    graph, meta = voice_graph.graph(project, shot, draft, model_dir, mode, seed, "pending_voice")
    source = {"schema_version": 1, "shot_id": sid,
              "speech_intent_sha256": _speech_intent(project, shot),
              "intent": {"mode": draft["mode"], "speaker": draft["speaker"], "text": shot["narration"]},
              "recipe": meta, "initial_graph_sha256": audio_store.sha_object(graph)}
    if attempt_nonce is not None:
        source.update(schema_version=2, attempt_nonce=storage.ident(attempt_nonce, 32, "voice attempt nonce"))
    ident = audio_store.sha_object(source)
    graph["90"]["inputs"]["filename_prefix"] = "studio_voice_" + ident[:32]
    plan = {**source, "plan_id": ident, "project_revision": storage.sha(raw),
            "graph_sha256": audio_store.sha_object(graph),
            "output_prefix": graph["90"]["inputs"]["filename_prefix"]}
    _guard(root, raw)
    return root, raw, plan, graph


def plan(project_dir, sid, model_dir, mode, *, seed=None, attempt_nonce=None):
    """Read-only preview; no model load, queue, filesystem creation or license approval."""
    _, _, info, _ = _compile(project_dir, sid, model_dir, mode, seed, attempt_nonce)
    return info | {"status": "preview", "capabilities": "unchecked"}


def prepare(project_dir, sid, model_dir, mode, *, project_revision, plan_id,
            confirm_authorized=False, seed=None, api=None, attempt_nonce=None):
    storage.fail(confirm_authorized is True, "须确认台词与声线使用权，不进行声音克隆")
    root, raw, info, graph = _compile(project_dir, sid, model_dir, mode, seed, attempt_nonce)
    _check_revision(raw, project_revision)
    storage.fail(info["plan_id"] == storage.ident(plan_id,64,"voice plan ID"),
                 "配音模型、台词或声线计划已变化")
    api = api if api is not None else comfy_api.LocalMusicClient()
    # No fallback to another model or save schema; validate the exact installed graph.
    validate_live(graph, api.capabilities())
    base = _base(info["plan_id"])
    with _claim(root):
        def guard():
            _guard(root, raw)
            *_, current, current_graph = _compile(root, sid, model_dir, mode, seed, attempt_nonce)
            storage.fail(current == info and current_graph == graph, "备份期间模型或台词已变化")
        guard()
        record = info | {"backend": api.identity, "authorized": True}
        # Reuse a previously prepared exact graph across unrelated project
        # approvals, preserving the original preparation revision.
        existing, state = _single(root, base + "/plan.json")
        if state is not None:
            prior = _document(root, base + "/plan.json")
            storage.ident(prior.get("project_revision"), 64, "source project revision")
            storage.fail(prior | {"project_revision": record["project_revision"]} == record,
                         "原配音计划凭据或本机服务不符")
            record = prior
        _publish(root, base + "/plan.json", storage.encoded(record), guard)
        _publish(root, base + "/graph.json", storage.encoded(graph), guard)
    return record | {"status": "prepared", "graph_path": base + "/graph.json",
                     "note": "只准备已预检的本地图，未排队。明确执行一次原 API JSON 后，使用实际 prompt_id 导入。"
                             "完整本地模型目录已检查；未验证权重内容或实际推理。"}


def _prepared(root, ident):
    prefix = _base(ident)
    saved = _document(root, prefix + "/plan.json")
    graph = _document(root, prefix + "/graph.json")
    recipe = saved["recipe"]
    storage.fail(saved.get("plan_id") == ident and saved.get("authorized") is True,
                 "不是明确授权准备的配音计划")
    _, raw, current, expected = _compile(root, saved["shot_id"], recipe["model_directory"],
                                         recipe["voice_route"], recipe["seed"], saved.get("attempt_nonce"))
    storage.ident(saved.get("project_revision"), 64, "source project revision")
    storage.fail(saved | {"project_revision": current["project_revision"]}
                 == current | {"backend": saved.get("backend"), "authorized": True}
                 and graph == expected, "原准备图、台词或声线模型已变化")
    return raw, saved


def _candidate_id(record):
    return audio_store.sha_object(record)


def _publish_candidate(root, raw, sid, proof, data, suffix, *, source_revision=None):
    storage.fail(0 < len(data) <= _MAX_AUDIO and suffix in (".wav", ".flac", ".mp3"), "配音文件大小或格式不支持")
    meta = audio_store.inspect_bytes(data, suffix)
    storage.fail(meta["duration"] <= 60, "单镜配音候选超过 60 秒，拆分后重新导入")
    _, current_raw, project, shot, _ = _context(root, sid)
    storage.fail(current_raw == raw, "读入期间工程已变化")
    evidence = {"schema_version": 1, "shot_id": sid, "project_revision": source_revision or storage.sha(raw),
                "speech_intent_sha256": _speech_intent(project, shot),
                "provenance": proof, "audio": meta, "format": suffix}
    cid = _candidate_id(evidence)
    base = _base(cid)
    location = base + "/candidate" + suffix
    receipt = evidence | {"candidate_id": cid, "path": location}
    def guard():
        _guard(root, raw)
    _publish(root, location, data, guard)
    _publish(root, base + "/candidate.json", storage.encoded(receipt), guard)
    return receipt | {"status": "needs_review"}


def import_history(project_dir, plan_id, prompt_id, *, api=None):
    """GET-only import; the actual local job must match the frozen graph exactly."""
    root = storage.root_path(project_dir)
    ident = storage.ident(plan_id, 64, "voice plan ID")
    prompt = comfy_api.job_id(prompt_id)
    with _claim(root):
        raw, record = _prepared(root, ident)
        storage.fail(record.get("schema_version") == 1, "运行器配音必须使用 recover")
        api = api if api is not None else comfy_api.LocalMusicClient()
        storage.fail(api.identity == record["backend"], "只能恢复原本地 ComfyUI 地址")
        history = api.lookup(prompt)
        binding = {"prompt_id": prompt, "graph_sha256": record["graph_sha256"],
                   "output_prefix": record["output_prefix"]}
        status = comfy_api.history_status(history, binding)
        storage.fail(status.get("completed") is True and status.get("status_str") == "success",
                     "原配音作业尚未证明成功")
        name = comfy_api.output_name(history, binding)
        api.check_output()
        data = api.read_output(name)
        storage.fail(_prepared(root, ident) == (raw, record), "导入期间已准备的配音图发生变化")
        return _publish_candidate(root, raw, record["shot_id"],
                                  {"kind": "exact_local_history", "plan_id": ident,
                                   "prompt_id": prompt, "graph_sha256": record["graph_sha256"]},
                                  data, ".flac")


def import_audio(project_dir, sid, path, sha256, *, project_revision, authorized=False):
    """Explicit import of an existing authorized recording, never a model claim."""
    storage.fail(authorized is True, "须确认已有配音与台词使用权")
    root, raw, *_ = _context(project_dir, sid)
    _check_revision(raw, project_revision)
    rel = storage.relative(path)
    storage.fail(not rel.startswith(_BASE + "/"), "候选及审计账本不允许重新导入")
    with _claim(root):
        _guard(root, raw)
        _single(root, rel)
        data, suffix, digest = audio_store.input_audio(root, rel, sha256)
        _single(root, rel)
        return _publish_candidate(root, raw, sid,
                                  {"kind": "authorized_local_audio", "source_path": rel,
                                   "source_sha256": digest}, data, suffix)


def _candidate(root, ident, *, decode=True):
    base = _base(ident)
    rec = _document(root, base + "/candidate.json")
    suffix = rec.get("format")
    storage.fail(suffix in (".wav", ".flac", ".mp3")
                 and rec.get("candidate_id") == ident and rec.get("path") == base + "/candidate" + suffix,
                 "配音候选路径或凭据无效")
    evidence = {k: v for k, v in rec.items() if k not in ("candidate_id", "path")}
    storage.fail(_candidate_id(evidence) == ident, "配音候选收据已改变")
    data = _read(root, rec["path"], _MAX_AUDIO)
    storage.fail(storage.sha(data) == rec["audio"]["sha256"] and len(data) == rec["audio"]["size"],
                 "配音候选音频已改变")
    if decode:
        storage.fail(audio_store.inspect_bytes(data, suffix) == rec["audio"], "配音候选音频无法完整解码")
    return rec


def _agent_voice_decision(root, rec, ref, audio, windows, *, for_apply):
    # Keep the decision dependency lazy; historical human approvals require
    # neither a delegated run nor an Agent decision ledger.
    from .decision import verify_decision
    binding = {"shot_id": rec["shot_id"], "candidate_id": rec["candidate_id"],
               "sha256": audio["sha256"], "offset_seconds": audio["offset_seconds"],
               "duration_seconds": audio["duration_seconds"], "windows": windows}
    decision = verify_decision(root, ref, action="approve_voice", binding=binding, for_apply=for_apply)
    obs = decision.get("observation")
    storage.fail(decision.get("actor") == "delegated_agent" and decision.get("conclusion") == "approve"
                 and isinstance(obs, dict) and obs.get("method") in ("audio_listen", "mixed_review")
                 and isinstance(obs.get("notes"), str) and bool(obs["notes"].strip())
                 and isinstance(obs.get("evidence"), list)
                 and any(isinstance(e, dict) and e.get("path") == rec["path"]
                         and e.get("sha256") == rec["audio"]["sha256"] for e in obs["evidence"]),
                 "Agent 配音审批缺少此候选的实际核听证据")
    return decision


def require_voice_binding(project_dir, project, shot, normalized):
    """Verify only managed voices, even after an otherwise legitimate project edit."""
    audio = normalized.get("audio")
    if audio is None or not audio["path"].casefold().startswith(_BASE.casefold()+"/"):
        return
    root = storage.root_path(project_dir)
    parts = audio["path"].split("/")
    storage.fail(len(parts) == 6 and "/".join(parts[:4]) == _BASE + "/records"
                 and parts[5] in ("candidate.wav", "candidate.flac", "candidate.mp3"),
                 "导演配音路径必须绑定明确候选及审批")
    ident = storage.ident(parts[4],64,"voice candidate ID")
    rec = _candidate(root, ident, decode=False)
    storage.fail(rec["path"] == audio["path"] and rec["shot_id"] == shot["shot_id"]
                 and rec.get("speech_intent_sha256") == _speech_intent(project, shot),
                 "导演配音对应的台词、说话人、声线或镜长已变化，须重新核对音频")
    wanted_audio = {k:audio[k] for k in ("path","sha256","approved","offset_seconds","duration_seconds")}
    approvals = storage.directory(root, _base(ident) + "/approvals")
    found = False
    if approvals.is_dir():
        from itertools import islice
        files = list(islice(approvals.iterdir(), 101))
        storage.fail(len(files) <= 100, "配音审批超过安全检查上限")
        for item in files:
            if item.suffix != ".json":
                continue
            rid = storage.ident(item.stem,64,"voice approval ID")
            receipt = _document(root, _base(ident) + "/approvals/" + item.name)
            storage.fail(audio_store.sha_object(receipt) == rid, "导演配音审批凭据已变化")
            if (receipt.get("candidate_id") == ident and receipt.get("shot_id") == shot["shot_id"]
                    and receipt.get("sha256") == audio["sha256"]
                    and receipt.get("audio") == wanted_audio and receipt.get("windows") == normalized["windows"]):
                if receipt.get("schema_version") == 2:
                    storage.fail(receipt.get("actor") == "delegated_agent" and "confirmed_listen" not in receipt,
                                 "Agent 配音审批不能伪装成人工核听")
                    _agent_voice_decision(root, rec, receipt["decision_ref"], receipt["audio"], receipt["windows"],
                                          for_apply=False)
                    found = True
                elif receipt.get("confirmed_listen") is True:
                    storage.fail("decision_ref" not in receipt and "actor" not in receipt,
                                 "旧人工配音审批凭据无效")
                    found = True
    storage.fail(found and rec["audio"]["sha256"] == audio["sha256"],
                 "导演配音缺少当前确切音频区间/发声窗口的核听批准")


def approve(project_dir, ident, sha256, *, project_revision, offset_seconds,
            duration_seconds, windows, confirmed_listen=False, replace=False, decision_ref=None):
    """Bind one listened candidate and explicit timing windows to the actual project."""
    storage.fail((decision_ref is None and confirmed_listen is True)
                 or (decision_ref is not None and confirmed_listen is False),
                 "须明确人工核听或独立 Agent 观察决策，不可混用")
    root = storage.root_path(project_dir)
    storage.ident(ident,64,"voice candidate ID")
    storage.ident(sha256,64,"voice SHA-256")
    with _claim(root):
        rec = _candidate(root, ident)
        _, raw, project, shot, draft = _context(root, rec["shot_id"])
        _check_revision(raw, project_revision)
        storage.fail(rec.get("speech_intent_sha256") == _speech_intent(project, shot)
                     and rec["audio"]["sha256"] == sha256,
                     "候选不属于当前作者台词/说话人/声线/镜长版本或 SHA 不同")
        storage.fail(not draft.get("audio") or replace is True, "已有批准对白音轨，明确 --replace 才能替换")
        proposed = copy.deepcopy(project)
        selected = next(s for s in proposed["shots"] if s["shot_id"] == rec["shot_id"])
        new = selected["production"]["dialogue"]
        new["audio"] = {"path": rec["path"], "sha256": sha256, "approved": True,
                        "offset_seconds": offset_seconds, "duration_seconds": duration_seconds}
        new["windows"] = windows
        normalized = normalize_dialogue(proposed, selected)
        _verify_audio(root, normalized["audio"])
        before = storage.version(root, "project.json")
        def guard():
            _guard(root, raw)
            storage.fail(before == storage.version(root, "project.json")
                         and _candidate(root, ident, decode=False) == rec, "批准期间工程或配音已改变")
            if decision_ref is not None:
                _agent_voice_decision(root, rec, decision_ref, new["audio"], windows, for_apply=True)
        approval = {"candidate_id": ident, "sha256": sha256, "project_revision": project_revision,
                    "shot_id": rec["shot_id"], "confirmed_listen": True,
                    "audio": new["audio"], "windows": windows}
        if decision_ref is not None:
            _agent_voice_decision(root, rec, decision_ref, new["audio"], windows, for_apply=True)
            del approval["confirmed_listen"]
            approval.update(schema_version=2, actor="delegated_agent", decision_ref=decision_ref)
        aid = audio_store.sha_object(approval)
        _publish(root, _base(ident) + "/approvals/" + aid + ".json", storage.encoded(approval), guard)
        result = _replace_project(root, raw, proposed, guard)
        return result | {"status": "approved", "shot_id": rec["shot_id"],
                         "candidate_id": ident, "approval_id": aid, "audio": new["audio"]}
