"""Bounded local delegation and explicit Agent decision evidence.

These records preserve provenance in a cooperating local workflow; they are not
cryptographic proof of a chat user's identity or the Agent's subjective judgement.
No JSON in project.json creates a delegation, and no function executes a command.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import secrets
import time

from ai_studio.core.asset_tasks.ledger import storage

BASE = "output/runner"
_MAX_PROJECT = 8 << 20
_MAX_RECORD = 1 << 20
_MAX_EVIDENCE_FILE = 8 << 30
_MAX_EVIDENCE_TOTAL = 32 << 30
_MAX_TTL = 7 * 86400
_ACTIONS = frozenset("""
    initialize prepare_asset render_asset recover_asset review_asset approve_asset
    promote_asset render_music recover_music approve_music import_music analyze_music
    apply_music_analysis approve_timeline prepare_voice render_voice recover_voice
    approve_voice import_voice render_shot recover_shot new_take review_plan
    approve_plan select_stills select_final approve_soundtrack approve_soundtrack_asset
    import_soundtrack mix_soundtrack postprocess reopen_stills
""".split())
_LIMITS = {"max_jobs": 4096, "max_steps": 9000, "max_attempts_per_shot": 20,
           "max_attempts_per_asset": 20, "max_attempts_per_voice": 20}
_METHODS = {"actual_review", "image_view", "audio_listen", "video_view",
            "mixed_review", "technical_check"}
_APPROVALS = {
    "approve_asset", "promote_asset", "approve_music", "approve_voice",
    "apply_music_analysis", "approve_timeline", "approve_plan", "select_stills",
    "select_final", "approve_soundtrack", "approve_soundtrack_asset",
    "new_take", "reopen_stills", "postprocess",
}
_AUDIO_DECISIONS = {"approve_music", "approve_voice", "approve_soundtrack_asset"}
_MEDIA_KINDS = {"file", "image", "audio", "video", "text", "plan", "review", "json", "html"}


def _fail(condition, message):
    if not condition:
        raise ValueError(message)


def _obj(value, fields, label):
    _fail(isinstance(value, dict) and set(value) == fields, f"无效的 {label} 字段")
    return value


def _text(value, label, maximum=2048):
    _fail(isinstance(value, str) and 0 < len(value.strip()) <= maximum
          and value == value.strip() and "\0" not in value, f"无效的 {label}")
    return value


def _digest(value, label):
    return storage.ident(value, 64, label)


def _run(value):
    return storage.ident(value, 32, "run_id")


def _project_revision(root):
    return storage.sha(storage.bounded(root, "project.json", _MAX_PROJECT))


def _check_project_kind(root, kind):
    # Uninitialized legacy/new drafts have no declared kind yet. Never use
    # delegation to reinterpret an explicitly different production kind.
    project = json.loads(storage.bounded(root, "project.json", _MAX_PROJECT).decode("utf-8-sig"))
    _fail(isinstance(project, dict), "作品必须是已写入的工程对象")
    production = project.get("production")
    authored = production.get("kind") if isinstance(production, dict) else None
    for value in (authored, project.get("production_kind")):
        _fail(value is None or value == kind or value == "animation" and kind == "comic",
              "委托作品类型与工程不匹配")


def _root_identity(root):
    return storage.sha(str(storage.root_path(root)).encode("utf-8"))


def _record_path(run_id, name):
    return f"{BASE}/{_run(run_id)}/{name}"


def _read(root, rel):
    before = storage.version(root, rel)
    _fail(0 < before[2] <= _MAX_RECORD, "委托凭据超限")
    with storage.verified_read(root, rel, before, single_link=True) as stream:
        raw = stream.read(_MAX_RECORD + 1)
    _fail(len(raw) == before[2], "委托凭据在读取时变化")
    row = json.loads(raw.decode("utf-8"))
    _fail(isinstance(row, dict) and storage.encoded(row) == raw, "委托凭据非规范编码")
    return row


def _publish(root, rel, value, guard=None):
    raw = storage.encoded(value)
    _fail(len(raw) <= _MAX_RECORD, "委托凭据超限")
    path = storage.checked(root, rel)
    if path.exists():
        _fail(path.stat().st_nlink == 1, "委托凭据不得为硬链接")
    storage.publish(root, rel, raw, guard=guard)
    _fail(storage.encoded(_read(root, rel)) == raw, "发布后委托凭据变化")


def _destination(value):
    rel = storage.relative(value)
    _fail(rel == value and len(rel.split("/")) == 2 and rel.startswith("output/")
          and Path(rel).suffix.lower() == ".mp4", "委托输出须为 output/ 下独立 MP4")
    return rel


def _spec(value, issued_ns, *, check_current_routes=True):
    value = _obj(value, {"request_id", "kind", "actions", "limits", "expires_at",
                        "rights", "output"}, "作品委托")
    _text(value["request_id"], "用户本次委托来源", 256)
    _fail(value["kind"] in ("mv", "comic"), "无效的作品类型")
    actions = value["actions"]
    _fail(isinstance(actions, list) and 0 < len(actions) <= len(_ACTIONS)
          and all(isinstance(x, str) and x in _ACTIONS for x in actions)
          and len(set(actions)) == len(actions), "委托动作必须为有限白名单")
    limits = _obj(value["limits"], set(_LIMITS), "委托预算")
    _fail(all(type(limits[k]) is int and 1 <= limits[k] <= cap
              for k, cap in _LIMITS.items()), "委托预算超限或无效")
    expires = value["expires_at"]
    _fail(type(expires) is int and issued_ns < expires * 10**9
          <= issued_ns + _MAX_TTL * 10**9, "委托期限必须明确且不超过七日")
    rights = _obj(value["rights"], {"original_music", "authorized_audio", "voice_authorized",
                                    "music_routes", "voice_routes"}, "素材权利与路线")
    _fail(all(type(rights[k]) is bool for k in
              ("original_music", "authorized_audio", "voice_authorized")), "素材权利必须明确")
    from ai_studio.core.music.config import ROUTES
    music_routes = rights["music_routes"]
    _fail(isinstance(music_routes, list) and len(music_routes) <= 64,
          "音乐路线必须明确列出")
    seen = set()
    for route in music_routes:
        _obj(route, {"route_id", "license_url"}, "音乐路线")
        rid = _text(route["route_id"], "音乐路线 ID", 80)
        _text(route["license_url"], "音乐模型许可", 1024)
        _fail(rid not in seen and (not check_current_routes or
              rid in ROUTES and route["license_url"] == ROUTES[rid].license_url),
              "音乐路线重复或许可与本地已知配置不一致")
        seen.add(rid)
    voice_routes = rights["voice_routes"]
    _fail(isinstance(voice_routes, list) and len(voice_routes) <= 2
          and all(x in ("design", "custom") for x in voice_routes)
          and len(set(voice_routes)) == len(voice_routes), "配音路线必须明确列出")
    output = _obj(value["output"], {"destination", "postprocess"}, "交付范围")
    _destination(output["destination"])
    post = output["postprocess"]
    if post is not None:
        _obj(post, {"destination", "profile", "fps", "method"}, "后期范围")
        _fail(_destination(post["destination"]) != output["destination"],
              "后期不能覆盖原成片")
        _fail(post["profile"] in ("source", "1080p", "2k", "4k")
              and (post["fps"] == "source" or type(post["fps"]) is int and post["fps"] in (48, 60))
              and post["method"] in ("lanczos", "motion"), "后期参数不在允许范围")
    _fail(len(storage.encoded(value)) <= _MAX_RECORD, "委托范围过大")
    return value


def create_run_authorization(root, spec, *, expected_revision):
    """Explicitly register the caller's real, single-project instruction."""
    root = storage.root_path(root)
    rev = _digest(expected_revision, "project revision")
    issued = time.time_ns()
    spec = _spec(spec, issued)
    run_id = secrets.token_hex(16)
    def guard():
        _fail(_project_revision(root) == rev, "创建委托时工程已变化")
    guard()
    _check_project_kind(root, spec["kind"])
    body = {"schema_version": 1, "run_id": run_id, "root_sha256": _root_identity(root),
            "initial_revision": rev, "issued_ns": issued, "spec": spec}
    record = body | {"auth_sha256": storage.sha(storage.encoded(body))}
    _publish(root, _record_path(run_id, "authorization.json"), record, guard)
    return record


def _revocation(root, auth):
    rel = _record_path(auth["run_id"], "revoked.json")
    try:
        row = _read(root, rel)
    except FileNotFoundError:
        return None
    _obj(row, {"schema_version", "run_id", "auth_sha256", "revoked_ns", "reason"}, "委托撤销")
    _fail(type(row["schema_version"]) is int and row["schema_version"] == 1
          and row["run_id"] == auth["run_id"] and row["auth_sha256"] == auth["auth_sha256"]
          and type(row["revoked_ns"]) is int and auth["issued_ns"] <= row["revoked_ns"],
          "撤销凭据不匹配")
    _text(row["reason"], "撤销原因")
    return row


def read_authorization(root, run_id, *, active=False):
    root = storage.root_path(root)
    row = _read(root, _record_path(run_id, "authorization.json"))
    _obj(row, {"schema_version", "run_id", "root_sha256", "initial_revision",
               "issued_ns", "spec", "auth_sha256"}, "作品委托凭据")
    _fail(type(row["schema_version"]) is int and row["schema_version"] == 1
          and row["run_id"] == _run(run_id) and row["root_sha256"] == _root_identity(root)
          and type(row["issued_ns"]) is int and 0 < row["issued_ns"] <= time.time_ns()
          and row["auth_sha256"] == storage.sha(storage.encoded(
              {k: v for k, v in row.items() if k != "auth_sha256"})), "委托不属于此工程或已更改")
    _digest(row["initial_revision"], "initial revision")
    _spec(row["spec"], row["issued_ns"], check_current_routes=active)
    revoked = _revocation(root, row)
    if active:
        _check_project_kind(root, row["spec"]["kind"])
        _fail(revoked is None, "作品委托已撤销")
        _fail(time.time_ns() < row["spec"]["expires_at"] * 10**9, "作品委托已过期")
    return row


def revoke(root, run_id, *, reason):
    root = storage.root_path(root)
    auth = read_authorization(root, run_id)
    prior = _revocation(root, auth)
    if prior is not None:
        return prior
    record = {"schema_version": 1, "run_id": run_id, "auth_sha256": auth["auth_sha256"],
              "revoked_ns": time.time_ns(), "reason": _text(reason, "撤销原因")}
    _publish(root, _record_path(run_id, "revoked.json"), record,
             lambda: _fail(read_authorization(root, run_id) == auth, "委托已改变"))
    return record


def _binding(binding):
    _fail(isinstance(binding, dict) and binding and len(storage.encoded(binding)) <= _MAX_RECORD // 2,
          "决策必须有有界且明确的结构化证据绑定")
    return binding


def _music_approval_binding(root, candidate_id, *, allow_sfx=False):
    # Take provenance from the validated native start/result pair, never a
    # route claimed by the caller or inferred from the asset's audio bytes.
    from ai_studio.core.music import _candidate, storage as music_store
    from ai_studio.core.music.config import ROUTES
    project, _ = music_store.project(root)
    row, start, _, _ = _candidate(root, candidate_id, project)
    modes = ("song", "instrumental", "sfx") if allow_sfx else ("song", "instrumental")
    _fail(row["state"] == "ready" and not row["stale"] and row["mode"] in modes,
          "音乐候选尚未就绪、已失效或用途不符")
    route_id = row["route_id"]
    if route_id == "imported":
        _fail(start.get("authorized") is True and start.get("source_sha256") == row["sha256"],
              "导入候选缺少原始音频授权凭据")
        source = storage.relative(start.get("source_relpath"))
        _fail(source == start["source_relpath"], "无效的原始音频来源路径")
        source_kind, license_url = "authorized_local_audio", None
    else:
        license_url = ROUTES[route_id].license_url
        _fail(start.get("original_confirmed") is True and start.get("license_accepted") == license_url,
              "生成候选缺少当前路线的原始创作与许可凭据")
        source_kind = "generated"
    return {"candidate_id": row["candidate_id"], "sha256": row["sha256"], "path": row["relpath"],
            "mode": row["mode"], "route_id": route_id, "source_kind": source_kind,
            "license_url": license_url}


def music_approval_binding(root, candidate_id):
    """Read the exact current native music provenance for a new primary-track decision."""
    return _music_approval_binding(storage.root_path(root), candidate_id)


def soundtrack_asset_approval_binding(root, asset_id, sha256):
    """Conservatively bind any new soundtrack-library approval to its import source."""
    from ai_studio.core.soundtrack.library import read_asset
    root = storage.root_path(root)
    row = read_asset(root, asset_id, sha256)
    rec = {k: v for k, v in row.items() if k not in ("status", "approval_id")}
    source = row["source"]
    if source["kind"] == "authorized-music-candidate":
        track = _music_approval_binding(root, source["candidate_id"], allow_sfx=True)
        _fail(track["sha256"] == sha256 and source.get("route_id") == track["route_id"]
              and source.get("mode") == track["mode"], "音频素材与原始音乐候选来源不一致")
        provenance = {k: track[k] for k in ("source_kind", "route_id", "mode", "license_url")}
    else:
        provenance = {"source_kind": "authorized_local_audio", "mode": None,
                      "route_id": "imported", "license_url": None}
    return {"asset_id": row["asset_id"], "sha256": row["sha256"], "path": row["path"],
            "import_sha256": storage.sha(storage.encoded(rec)), **provenance}


def _check_music_rights(rights, binding, *, library=False):
    common = {"sha256", "path", "mode", "route_id", "source_kind", "license_url"}
    if library:
        _obj(binding, common | {"asset_id", "import_sha256"}, "声音素材批准绑定")
        _text(binding["asset_id"], "声音素材 ID", 64)
        _digest(binding["import_sha256"], "声音素材导入凭据 SHA-256")
        _fail(rights["authorized_audio"], "未明确授权使用已有声音素材库音频")
    else:
        _obj(binding, common | {"candidate_id"}, "音乐批准绑定")
        storage.ident(binding["candidate_id"], 32, "music candidate ID")
    _digest(binding["sha256"], "candidate SHA-256")
    _fail(storage.relative(binding["path"]) == binding["path"], "无效音乐候选路径")
    source, route, mode, license_url = (binding[k] for k in ("source_kind", "route_id", "mode", "license_url"))
    modes = ("song", "instrumental", "sfx") if library else ("song", "instrumental")
    if source == "authorized_local_audio":
        _fail(route == "imported" and license_url is None and (mode in modes or library and mode is None)
              and rights["authorized_audio"], "本次委托未授权使用该导入音频")
    else:
        _fail(source == "generated" and mode in modes and rights["original_music"]
              and any(route == r["route_id"] and license_url == r["license_url"]
                      for r in rights["music_routes"]), "本次委托未授权此原创音乐路线或其精确许可")


def _check_active_binding(root, action, binding):
    if action == "approve_music":
        exact = music_approval_binding(root, binding["candidate_id"])
    elif action == "approve_soundtrack_asset":
        exact = soundtrack_asset_approval_binding(root, binding["asset_id"], binding["sha256"])
    else:
        return
    _fail(storage.encoded(exact) == storage.encoded(binding), "当前音源及原始许可凭据与批准绑定不一致")


def _check_scope(auth, action, binding):
    spec = auth["spec"]
    _binding(binding)
    _fail(action in _ACTIONS and action in spec["actions"], "该动作不在本次作品委托范围")
    rights = spec["rights"]
    if action == "initialize":
        _fail(binding.get("kind") == spec["kind"], "不得初始化其他作品类型")
    if action == "render_music":
        _fail(rights["original_music"] and any(
            binding.get("route_id") == row["route_id"] for row in rights["music_routes"]),
            "缺少真实原创委托或已明确许可的音乐路线")
    elif action in ("prepare_voice", "render_voice"):
        route = binding.get("voice_route", binding.get("voice_model", binding.get("mode")))
        _fail(spec["kind"] == "comic" and rights["voice_authorized"]
              and route in rights["voice_routes"], "缺少明确授权的本地配音路线")
    elif action == "approve_voice":
        _fail(spec["kind"] == "comic" and rights["voice_authorized"], "无配音委托")
    elif action == "import_voice":
        _fail(spec["kind"] == "comic" and rights["authorized_audio"] and rights["voice_authorized"],
              "未授权导入该配音")
    elif action in ("import_music", "import_soundtrack"):
        _fail(rights["authorized_audio"], "未授权导入已有音频")
    elif action in ("approve_music", "approve_soundtrack_asset"):
        _check_music_rights(rights, binding, library=action == "approve_soundtrack_asset")
    elif action == "render_shot" and binding.get("new_take") is True:
        _fail("new_take" in spec["actions"], "本次委托不允许另起候选")
    elif action == "select_final":
        _fail(binding.get("destination") == spec["output"]["destination"], "成片路径超出委托范围")
    elif action == "postprocess":
        post = spec["output"]["postprocess"]
        _fail(post is not None and all(binding.get(k) == v for k, v in post.items()),
              "后期参数或输出路径超出委托范围")


def require_action(root, run_id, action, binding):
    """Check scope. Runner accounts for reserved effects under its own OS lock."""
    auth = read_authorization(root, run_id, active=True)
    _check_scope(auth, action, binding)
    _check_active_binding(root, action, binding)
    return auth


def _evidence_hash(root, path):
    before = storage.version(root, path)
    _fail(0 < before[2] <= _MAX_EVIDENCE_FILE, "观察文件为空或超限")
    digest = hashlib.sha256()
    total = 0
    with storage.verified_read(root, path, before, single_link=True) as stream:
        while chunk := stream.read(1 << 20):
            total += len(chunk)
            _fail(total <= _MAX_EVIDENCE_FILE, "观察文件超限")
            digest.update(chunk)
    _fail(total == before[2], "观察文件在核验时变化")
    return digest.hexdigest(), total


def _observation(root, action, binding, value, *, check_files):
    value = _obj(value, {"method", "evidence", "notes"}, "实际观察")
    method = value["method"]
    _fail(isinstance(method, str) and method in _METHODS, "未知的实际观察方式")
    _text(value["notes"], "真实观察理由", 16384)
    evidence = value["evidence"]
    _fail(isinstance(evidence, list) and 1 <= len(evidence) <= 2048, "缺少可核验的观察文件")
    seen, hashes, total = set(), set(), 0
    for item in evidence:
        _fail(isinstance(item, dict) and set(item) in ({"path", "sha256"}, {"path", "sha256", "kind"}),
              "观察证据须绑定工程内路径和 SHA-256")
        path = storage.relative(item["path"])
        _fail(path == item["path"] and path not in seen, "观察证据路径不规范或重复")
        # A decision or authorization record cannot serve as its own review evidence.
        _fail(not path.startswith(BASE + "/"), "委托日志不是创作观察文件")
        expected = _digest(item["sha256"], "observation SHA-256")
        _fail("kind" not in item or item["kind"] in _MEDIA_KINDS, "未知观察媒体类型")
        seen.add(path)
        hashes.add(expected)
        if check_files:
            actual, size = _evidence_hash(root, path)
            total += size
            _fail(total <= _MAX_EVIDENCE_TOTAL and actual == expected, "实际观察文件摘要不同或超限")
    required = set()
    if action in _AUDIO_DECISIONS or action == "approve_asset":
        audio = action in _AUDIO_DECISIONS
        methods = ("audio_listen", "mixed_review") if audio else ("image_view", "mixed_review")
        _fail(method in methods, "须实际核听该音频，不能由技术检查代替" if audio else "须实际查看素材候选")
        expected = _digest(binding.get("sha256"), "candidate SHA-256")
        required.add(expected)
        if "path" in binding:
            _fail(any(x["path"] == binding["path"] and x["sha256"] == expected for x in evidence),
                  "未观察候选的确切路径")
    if action == "approve_soundtrack":
        sources = binding.get("sources")
        _fail(isinstance(sources, list), "缺少声音计划的确定音源列表")
        if sources:
            _fail(method in ("audio_listen", "mixed_review"), "须实际核听选定的声音计划音源")
        for item in sources:
            _fail(any(x["path"] == item["path"] and x["sha256"] == item["sha256"] for x in evidence),
                  "未观察配乐计划的确切音源")
    if action == "approve_plan":
        required.update(_digest(binding[k], k) for k in ("page_sha256", "plan_sha256"))
    if action in ("select_stills", "select_final"):
        _fail(method in (("image_view", "mixed_review") if action == "select_stills"
                         else ("video_view", "mixed_review")), "须实际观察确切首帧或视频")
        selected = binding.get("selection")
        _fail(isinstance(selected, list) and selected, "缺少选定镜头的观察证据")
        for row in selected:
            artifact = row["artifact"]
            expected = _digest(artifact["sha256"], "selected artifact SHA-256")
            required.add(expected)
            _fail(any(x["path"] == artifact["path"] and x["sha256"] == expected for x in evidence),
                  "未观察选定候选的确切路径")
    _fail(required <= hashes, "实际观察没有覆盖当前批准的确切证据")
    return value


def record_decision(root, run_id, action, binding, *, project_revision, state_revision,
                    observation, conclusion="approve"):
    """Persist declared Agent observations of exact bytes, never a synthetic human approval."""
    root = storage.root_path(root)
    auth = require_action(root, run_id, action, binding)
    _fail(action in _APPROVALS and conclusion in ("approve", "reject", "retry"), "无效的 Agent 决策")
    revision = _digest(project_revision, "project revision")
    _digest(state_revision, "state revision")
    _fail(_project_revision(root) == revision, "当前工程已变化，须重新观察")
    _observation(root, action, binding, observation, check_files=True)
    record = {"schema_version": 1, "actor": "delegated_agent", "run_id": run_id,
              "auth_sha256": auth["auth_sha256"], "action": action, "binding": binding,
              "project_revision": revision, "state_revision": state_revision,
              "recorded_ns": time.time_ns(), "observation": observation, "conclusion": conclusion}
    ident = storage.sha(storage.encoded(record))
    def guard():
        _fail(require_action(root, run_id, action, binding) == auth
              and _project_revision(root) == revision, "记录决策期间授权或工程已变化")
    _publish(root, _record_path(run_id, f"decisions/{ident}.json"), record, guard)
    return {"run_id": run_id, "decision_id": ident}


def verify_decision(root, ref, *, action, binding, for_apply=False, conclusion="approve"):
    """Historical approvals survive expiration; new effects require the active grant."""
    root = storage.root_path(root)
    _obj(ref, {"run_id", "decision_id"}, "Agent 决策引用")
    run_id, ident = _run(ref["run_id"]), _digest(ref["decision_id"], "decision ID")
    auth = read_authorization(root, run_id, active=for_apply)
    row = _read(root, _record_path(run_id, f"decisions/{ident}.json"))
    _obj(row, {"schema_version", "actor", "run_id", "auth_sha256", "action", "binding",
               "project_revision", "state_revision", "recorded_ns", "observation", "conclusion"},
         "Agent 决策凭据")
    _fail(type(row["schema_version"]) is int and row["schema_version"] == 1
          and row["actor"] == "delegated_agent" and row["run_id"] == run_id
          and row["auth_sha256"] == auth["auth_sha256"] and storage.sha(storage.encoded(row)) == ident
          and action in _APPROVALS and row["action"] == action
          and storage.encoded(row["binding"]) == storage.encoded(binding)
          and conclusion in ("approve", "reject", "retry") and row["conclusion"] == conclusion,
          "Agent 决策、原证据或委托不匹配")
    _check_scope(auth, action, binding)
    _digest(row["project_revision"], "project revision")
    _digest(row["state_revision"], "state revision")
    stamp = row["recorded_ns"]
    revoke_row = _revocation(root, auth)
    _fail(type(stamp) is int and auth["issued_ns"] <= stamp <= time.time_ns()
          and stamp < auth["spec"]["expires_at"] * 10**9
          and (revoke_row is None or stamp < revoke_row["revoked_ns"]), "Agent 决策超出授权时段")
    if for_apply:
        _fail(_project_revision(root) == row["project_revision"], "决策对应的工程已变化")
        _check_active_binding(root, action, binding)
    _observation(root, action, binding, row["observation"], check_files=for_apply)
    if for_apply:
        _fail(read_authorization(root, run_id, active=True) == auth
              and _project_revision(root) == row["project_revision"], "核验期间授权或工程已变化")
    return row


def approval_fields(root, binding, action, human_label, decision_ref=None, *, for_apply=True):
    """For native record construction: preserve legacy human bytes exactly."""
    if decision_ref is None:
        return {"decision": human_label}
    verify_decision(root, decision_ref, action=action, binding=binding, for_apply=for_apply)
    return {"decision": "explicit-delegated-agent-" + action.replace("_", "-"),
            "decision_ref": decision_ref}


def check_approval_fields(root, row, binding, action, human_label):
    """Historical native record: accept exact legacy or a linked explicit Agent decision."""
    if row.get("decision") == human_label and "decision_ref" not in row:
        return {"decision": human_label}
    ref = row.get("decision_ref")
    _fail(ref is not None, "缺少明确的 Agent 决策凭据")
    fields = approval_fields(root, binding, action, human_label, ref, for_apply=False)
    _fail(all(row.get(k) == v for k, v in fields.items()), "审批决策类型与凭据不一致")
    return fields
