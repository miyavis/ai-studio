"""Bounded durable local Qwen3-TTS job dispatch; recovery is strictly GET-only."""
from __future__ import annotations

from itertools import islice

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.music import comfy_api, storage as audio_store
from ai_studio.core.music.graphs import validate_live
from . import director_voice as voice
from .director_init import _single

_MAX_ATTEMPTS = 5
_MAX_JOBS = 2000


def _optional(root, rel):
    _, state = _single(root, rel)
    return voice._document(root, rel) if state is not None else None


def _path(shot, plan):
    storage.fail(type(shot) is int and shot > 0, "无效镜号")
    return f"{voice._BASE}/jobs/{shot}/{storage.ident(plan, 64, 'voice plan ID')}"


def _binding(record):
    return {key: record[key] for key in
            ("plan_id", "shot_id", "speech_intent_sha256", "attempt_nonce",
             "graph_sha256", "output_prefix", "backend")}


def _v2(root, plan_id):
    raw, record = voice._prepared(root, plan_id)
    storage.fail(record.get("schema_version") == 2, "运行器只接受带显式 nonce 的 v2 配音计划")
    return raw, record


def _state(root, record):
    binding = _binding(record)
    path = _path(record["shot_id"], record["plan_id"])
    intent = _optional(root, path + "/dispatch.json")
    accepted = _optional(root, path + "/accepted.json")
    terminal = _optional(root, path + "/terminal.json")
    imported = _optional(root, path + "/imported.json")
    importing = _optional(root, path + "/importing.json")
    if intent is None:
        storage.fail(accepted is terminal is importing is imported is None, "孤立配音作业记录")
        return path, binding, None, None, None, None
    storage.fail(intent == binding, "配音提交记录已变化")
    if accepted is not None:
        storage.fail(accepted == binding | {"prompt_id": comfy_api.job_id(accepted.get("prompt_id"))},
                     "配音作业 ID 凭据已变化")
    if importing is not None:
        storage.fail(accepted is not None and terminal is None, "孤立配音导入记录")
    if terminal is not None:
        storage.fail(accepted is not None and terminal == accepted | {"status": "failed"},
                     "配音失败记录已变化")
    if imported is not None:
        storage.fail(accepted is not None and terminal is None and imported == accepted |
                     {"candidate_id": storage.ident(imported.get("candidate_id"),64,"voice candidate ID")},
                     "配音导入凭据已变化")
        rec = voice._candidate(root, imported["candidate_id"], decode=False)
        storage.fail(rec.get("speech_intent_sha256") == binding["speech_intent_sha256"]
                     and rec.get("provenance") == _proof(accepted), "已导入候选与原配音作业不符")
    return path, binding, intent, accepted, terminal, imported


def _proof(accepted):
    return {"kind": "exact_local_history", "plan_id": accepted["plan_id"],
            "prompt_id": accepted["prompt_id"], "graph_sha256": accepted["graph_sha256"]}


def _result(record, intent, accepted, terminal, imported):
    state = ("needs_review" if imported else "failed" if terminal else "submitted" if accepted
             else "unconfirmed" if intent else "prepared")
    return {"status": state, "plan_id": record["plan_id"], "shot_id": record["shot_id"],
            "attempt_nonce": record["attempt_nonce"], "prompt_id": accepted["prompt_id"] if accepted else None,
            "candidate_id": imported["candidate_id"] if imported else None}


def _guard(root, raw, record):
    storage.fail(voice._prepared(root, record["plan_id"]) == (raw, record),
                 "原准备图、台词或声线模型已变化")


def _publish(root, raw, record, path, value):
    voice._publish(root, path, storage.encoded(value), lambda: _guard(root, raw, record))


def _budget(root, record):
    base = f"{voice._BASE}/jobs/{record['shot_id']}"
    directory = storage.directory(root, base)
    if not directory.exists():
        return
    children = list(islice(directory.iterdir(), _MAX_JOBS + 1))
    storage.fail(len(children) <= _MAX_JOBS, "配音作业登记超过安全范围")
    count = 0
    for child in children:
        plan = storage.ident(child.name, 64, "voice plan ID")
        if plan == record["plan_id"]:
            continue
        old = _optional(root, _path(record["shot_id"], plan) + "/dispatch.json")
        if old is None:
            continue
        prepared = voice._document(root, voice._base(plan) + "/plan.json")
        graph = voice._document(root, voice._base(plan) + "/graph.json")
        storage.fail(prepared.get("schema_version") == 2 and prepared.get("authorized") is True
                     and old == _binding(prepared) and audio_store.sha_object(graph) == old["graph_sha256"]
                     and old.get("shot_id") == record["shot_id"] and old.get("plan_id") == plan,
                     "配音旧计划与提交登记已变化")
        # Do not recompile stale preparations here; edits are allowed to
        # invalidate results, but not to silently resurrect an unknown POST.
        # Every previous attempt on this shot must have a verified terminal
        # state, even when the author changed dialogue/voice in the meantime.
        # Only the numerical attempt budget is per speech intent.
        if old["speech_intent_sha256"] == record["speech_intent_sha256"]:
            count += 1
        end = _optional(root, _path(record["shot_id"], plan) + "/terminal.json")
        imported = _optional(root, _path(record["shot_id"], plan) + "/imported.json")
        accepted = _optional(root, _path(record["shot_id"], plan) + "/accepted.json")
        storage.fail(accepted is not None and accepted == old | {"prompt_id": comfy_api.job_id(accepted.get("prompt_id"))}
                     and ((end == accepted | {"status": "failed"} and imported is None) or
                          (end is None and imported is not None and imported == accepted |
                           {"candidate_id": storage.ident(imported.get("candidate_id"),64,"voice candidate ID")})),
                     "原配音作业尚未确认，请先 recover，不再提交")
        if imported is not None:
            candidate = voice._candidate(root, imported["candidate_id"], decode=False)
            storage.fail(candidate["shot_id"] == record["shot_id"]
                         and candidate["speech_intent_sha256"] == old["speech_intent_sha256"]
                         and candidate["provenance"] == _proof(accepted), "旧配音候选凭据变化")
    storage.fail(count < _MAX_ATTEMPTS, "当前台词的配音尝试上限为 5 次")


def status(project_dir, plan_id):
    root = storage.root_path(project_dir)
    _, record = _v2(root, plan_id)
    _, _, *states = _state(root, record)
    return _result(record, *states)


def submit(project_dir, plan_id, *, api=None):
    root = storage.root_path(project_dir)
    with voice._claim(root):
        raw, record = _v2(root, plan_id)
        path, binding, intent, accepted, terminal, imported = _state(root, record)
        if intent:
            return _result(record, intent, accepted, terminal, imported)
        api = api if api is not None else comfy_api.LocalMusicClient()
        storage.fail(api.identity == binding["backend"], "须使用原本地 ComfyUI")
        graph = voice._document(root, voice._base(plan_id) + "/graph.json")
        _budget(root, record)
        validate_live(graph, api.capabilities())
        api.check_output()
        _publish(root, raw, record, path + "/dispatch.json", binding)
        # No retry of POST, including response loss, malformed ID or process crash.
        _guard(root, raw, record)
        try:
            prompt = comfy_api.job_id(api.submit(graph))
        except (OSError, ValueError, RuntimeError):
            return _result(record, binding, None, None, None)
        accepted = binding | {"prompt_id": prompt}
        _publish(root, raw, record, path + "/accepted.json", accepted)
        return _result(record, binding, accepted, None, None)


def _import_pin(root, raw, record, path, accepted):
    importing = _optional(root, path + "/importing.json")
    if importing is None:
        return None, None
    storage.fail(importing == accepted | {"candidate_id": storage.ident(importing.get("candidate_id"),64,"voice candidate ID"),
                   "source_revision": storage.ident(importing.get("source_revision"),64,"project revision"),
                   "audio": importing["audio"]}, "配音导入记录已变化")
    prior = _optional(root, voice._base(importing["candidate_id"]) + "/candidate.json")
    if prior is None:
        return importing, None
    rec = voice._candidate(root, importing["candidate_id"], decode=True)
    storage.fail(rec["audio"] == importing["audio"] and rec["provenance"] == _proof(accepted)
                 and rec["shot_id"] == accepted["shot_id"] and rec["format"] == ".flac"
                 and rec["project_revision"] == importing["source_revision"]
                 and rec["speech_intent_sha256"] == accepted["speech_intent_sha256"],
                 "恢复的配音候选与原导入记录不符")
    imported = accepted | {"candidate_id": importing["candidate_id"]}
    _publish(root, raw, record, path + "/imported.json", imported)
    return importing, imported


def recover(project_dir, plan_id, *, api=None):
    root = storage.root_path(project_dir)
    with voice._claim(root):
        raw, record = _v2(root, plan_id)
        path, binding, intent, accepted, terminal, imported = _state(root, record)
        if not intent or terminal or imported:
            return _result(record, intent, accepted, terminal, imported)
        if accepted is not None:
            _, imported = _import_pin(root, raw, record, path, accepted)
            if imported:
                return _result(record, intent, accepted, None, imported)
        api = api if api is not None else comfy_api.LocalMusicClient()
        storage.fail(api.identity == binding["backend"], "须使用原本地 ComfyUI")
        if accepted is None:
            recent = api.recent()
            storage.fail(isinstance(recent, dict) and len(recent) <= 64, "历史记录超限")
            matches = []
            for prompt, history in recent.items():
                row = history.get("prompt") if isinstance(history, dict) else None
                if isinstance(row, list) and len(row) >= 3 and isinstance(row[2], dict) and (
                        audio_store.sha_object(row[2]) == record["graph_sha256"]):
                    candidate = binding | {"prompt_id": comfy_api.job_id(prompt)}
                    comfy_api.history_status(history, candidate)
                    matches.append((candidate, history))
            storage.fail(len(matches) <= 1, "多个原图作业匹配，拒绝猜测")
            if not matches:
                return _result(record, intent, None, None, None)
            accepted, history = matches[0]
            _publish(root, raw, record, path + "/accepted.json", accepted)
        else:
            history = api.lookup(accepted["prompt_id"])
        if history is None:
            return _result(record, intent, accepted, None, None)
        state = comfy_api.history_status(history, accepted)
        if state.get("status_str") == "error":
            terminal = accepted | {"status": "failed"}
            _publish(root, raw, record, path + "/terminal.json", terminal)
            return _result(record, intent, accepted, terminal, None)
        if state.get("completed") is not True or state.get("status_str") != "success":
            return _result(record, intent, accepted, None, None)
        name = comfy_api.output_name(history, accepted)
        # Save immutable import pin before candidate publish, recovering same ID
        # after crash even if an unrelated project revision has since changed.
        importing, imported = _import_pin(root, raw, record, path, accepted)
        if imported:
            return _result(record, intent, accepted, None, imported)
        api.check_output()
        data = api.read_output(name)
        storage.fail(0 < len(data) <= voice._MAX_AUDIO, "配音音频大小超限")
        meta = audio_store.inspect_bytes(data, ".flac")
        storage.fail(meta["duration"] <= 60, "单镜配音候选超过 60 秒")
        source_revision = importing["source_revision"] if importing else storage.sha(raw)
        evidence = {"schema_version": 1, "shot_id": record["shot_id"], "project_revision": source_revision,
                    "speech_intent_sha256": record["speech_intent_sha256"], "provenance": _proof(accepted),
                    "audio": meta, "format": ".flac"}
        cid = voice._candidate_id(evidence)
        pin = accepted | {"candidate_id": cid, "source_revision": source_revision, "audio": meta}
        storage.fail(importing is None or importing == pin, "导入中的原音频已变化")
        _publish(root, raw, record, path + "/importing.json", pin)
        _guard(root, raw, record)
        rec = voice._publish_candidate(root, raw, record["shot_id"], _proof(accepted), data, ".flac",
                                       source_revision=source_revision)
        storage.fail(rec["candidate_id"] == cid, "导入候选身份不符")
        imported = accepted | {"candidate_id": cid}
        _publish(root, raw, record, path + "/imported.json", imported)
        return _result(record, intent, accepted, None, imported)
