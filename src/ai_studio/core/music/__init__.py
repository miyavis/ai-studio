"""Explicit original-music candidates, local audition and soundtrack locking."""
from __future__ import annotations

from datetime import datetime, timezone
from functools import wraps

from ai_studio.core.asset_tasks.ledger import storage as asset_storage

from . import comfy_api, storage as ledger
from .config import MODES, ROUTES, MusicError, effective_seed, intent, need, routes
from .graphs import OUTPUT, adapt_output, compile_graph, validate_live

__all__ = ["MusicError", "routes", "status", "preflight", "render", "recover", "abandon", "import_audio", "approve", "selected_track"]


def _music_errors(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except MusicError:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            raise MusicError(str(exc)) from exc
    return call


def _current(project, start):
    if start["route_id"] == "imported":
        return True
    try:
        return ledger.sha_object(intent(project, start["route_id"], start["mode"])) == start["intent_sha256"]
    except MusicError:
        return False


def _candidate(root, cid, project):
    base = ledger.base(cid)
    start = ledger.validate_start(ledger.read(root, base + "/start.json"), cid)
    # Read the terminal marker before the earlier immutable transitions so a
    # concurrent successful recovery cannot appear to violate transition order.
    terminal = ledger.read(root, base + "/result.json")
    dispatched, accepted = comfy_api.checkpoints(root, cid, start)
    view = {"candidate_id": cid, "route_id": start["route_id"], "mode": start["mode"],
            "stale": not _current(project, start)}
    if start["route_id"] != "imported":
        view.update(seed=start["seed"], recipe_sha256=start["recipe_sha256"])
        if "lora" in start:
            from .lora import pin
            view["lora"] = pin(start["lora"], start["route_id"])
            proof = start.get("lora_evidence")
            need(isinstance(proof, dict) and proof.get("adapter_sha256") == start["lora"]["sha256"],
                 "LoRA 候选缺少实际模型验证凭证")
            view["lora_evidence"] = proof
    if accepted is not None:
        view.update(prompt_id=accepted["prompt_id"], graph_sha256=accepted["graph_sha256"])
    if terminal is not None:
        result = ledger.validate_result(terminal, cid)
        need(result.get("start_sha256") == ledger.sha_object(start),
             "音乐候选结果与原始尝试记录不匹配")
        if start["route_id"] != "imported":
            if result["state"] == "failed" and "rejection" in result:
                need(dispatched is not None and accepted is None and
                     result.get("pending_sha256") == comfy_api.pending_hash(dispatched, None),
                     "音乐明确拒绝记录缺少原始提交证明")
                comfy_api.validate_rejection(result["rejection"])
            elif result["state"] == "abandoned":
                need(dispatched is not None and result.get("checked_queue_history") is True and
                     result.get("previous_state") == ("submitted" if accepted else "unconfirmed") and
                     result.get("pending_sha256") == comfy_api.pending_hash(dispatched, accepted) and
                     result.get("prompt_id") == (accepted["prompt_id"] if accepted else None),
                     "音乐人工终止记录缺少原始提交证明")
                _abandon_reason(result.get("reason"))
            else:
                need(accepted is not None and result.get("prompt_id") == accepted["prompt_id"]
                     and result.get("graph_sha256") == accepted["graph_sha256"],
                     "音乐候选结果缺少原始提交与模型图凭据")
        view.update(result)
    else:
        view["state"] = "submitted" if accepted else "unconfirmed" if dispatched else "interrupted"
        if dispatched is not None:
            view["pending_sha256"] = comfy_api.pending_hash(dispatched, accepted)
    return view, start, dispatched, accepted


def _selected(root, project, selection):
    info, _, _, _ = _candidate(root, selection["candidate_id"], project)
    need(info["state"] == "ready" and info["sha256"] == selection["candidate_sha256"],
         "音乐定稿候选已不可用")
    need(not info["stale"], "音乐配置已变更，旧定稿失效")
    need(info["mode"] != "sfx", "音效候选不可作为主音轨")
    ledger.verify_audio(root, info["relpath"], info["sha256"])
    return {k: info[k] for k in ("candidate_id", "relpath", "sha256", "duration", "route_id", "mode")} | {
        "approval_id": selection["approval_id"]}


@_music_errors
def selected_track(project_dir, *, required=True):
    root = asset_storage.root_path(project_dir)
    selection = ledger.selection(root)
    if selection is None:
        need(not required, "请先试听并定稿主音轨")
        return None
    project, revision = ledger.project(root)
    result = _selected(root, project, selection)
    need(ledger.selection(root) == selection and ledger.project(root)[1] == revision,
         "音乐定稿或项目配置在读取时发生变化")
    return result


@_music_errors
def status(project_dir):
    root = asset_storage.root_path(project_dir)
    project, _ = ledger.project(root)
    candidates = [_candidate(root, cid, project)[0] for cid in ledger.ids(root)]
    selection = ledger.selection(root)
    selected, err = None, None
    if selection:
        try:
            selected = selected_track(root)
            need(selected is not None and selected["approval_id"] == selection["approval_id"], "音乐定稿变化，请刷新")
        except (OSError, ValueError) as exc:
            selected, err = None, str(exc)
    return {"candidates": candidates, "selected": selected, "selection_error": err,
            "active_approval_id": selection["approval_id"] if selection else None, "routes": routes()}


def _recipe(project, route_id, mode, seed, prefix, *, randomize):
    p = intent(project, route_id, mode)
    seed = effective_seed(project, seed, randomize=randomize)
    graph = compile_graph(p, seed, prefix)
    # A stable recipe hash excludes the per-job output filename, not the
    # accepted graph hash used to prove a recovery.
    identity = compile_graph(p, seed, "studio_music_recipe")
    if p.get("lora"):
        identity = {"graph": identity, "lora": p["lora"]}
    return p, seed, graph, ledger.sha_object(identity)


def _verify_lora(api, payload):
    adapter = payload.get("lora")
    if adapter is None:
        return None
    need(callable(getattr(api, "verify_lora", None)), "当前本地服务无法核验实际 LoRA 模型，不会忽略它")
    proof = api.verify_lora(ROUTES[payload["route_id"]], adapter)
    need(isinstance(proof, dict) and proof.get("adapter_sha256") == adapter["sha256"],
         "LoRA 缺少实际文件与基座匹配凭据")
    return proof


@_music_errors
def preflight(project_dir, route_id, *, mode="song", seed=None, api=None):
    root = asset_storage.root_path(project_dir)
    project, _ = ledger.project(root)
    p, seed, graph, recipe = _recipe(project, route_id, mode, seed, "studio_music_preflight", randomize=False)
    api = api if api is not None else comfy_api.LocalMusicClient()
    capabilities = api.capabilities()
    adapt_output(graph, capabilities)
    validate_live(graph, capabilities)
    api.check_output()
    lora_proof = _verify_lora(api, p)
    return ROUTES[route_id].public(route_id) | ({"lora": p["lora"], "lora_evidence": lora_proof}
                                                if lora_proof is not None else {}) | {
        "mode": mode, "seed": seed, "requested_seconds": p["duration"], "recipe_sha256": recipe,
        "availability": "preflight_passed", "gpu_tested": False, "output_node": graph[OUTPUT]["class_type"]}


def _result(root, start, data, suffix, *, receipt=None, guard=None):
    cid = start["candidate_id"]
    result = {"candidate_id": cid, "state": "ready", "start_sha256": ledger.sha_object(start),
              "relpath": ledger.candidate_path(cid, suffix), **ledger.inspect_bytes(data, suffix)}
    if receipt:
        result.update(prompt_id=receipt["prompt_id"], graph_sha256=receipt["graph_sha256"])
    target = result["relpath"]
    ledger.path(root, target, mkdir=True)
    asset_storage.publish(root, target, data, guard=guard)
    ledger.write(root, ledger.base(cid) + "/result.json", result, guard=guard)
    return result


def _finish(root, start, receipt, history, api, guard):
    cid = start["candidate_id"]
    if history is None:
        return {"candidate_id": cid, "state": "submitted", "prompt_id": receipt["prompt_id"],
                "graph_sha256": receipt["graph_sha256"]}
    remote = comfy_api.history_status(history, receipt)
    if remote.get("status_str") == "error":
        row = {"candidate_id": cid, "state": "failed", "start_sha256": ledger.sha_object(start),
               "prompt_id": receipt["prompt_id"], "graph_sha256": receipt["graph_sha256"],
               "reason": "ComfyUI 已确认原作业失败，请检查本机日志"}
        ledger.write(root, ledger.base(cid) + "/result.json", row)
        return row
    need(remote.get("status_str") == "success" and remote.get("completed") is True,
         "ComfyUI 尚未证明原音乐作业成功")
    if guard:
        guard()
    if start.get("lora") is not None:
        need(_verify_lora(api, start) == start["lora_evidence"],
             "LoRA 文件、实际基座或原生映射已变化；无法发布旧作业结果")
    name = comfy_api.output_name(history, receipt)
    data = api.read_output(name)
    row = _result(root, start, data, ".flac", receipt=receipt, guard=guard)
    return row


def _claim(root):
    # Workbench job locks and the CLI both converge on this local project lock.
    ledger.path(root, ledger.BASE + "/claim.lock")
    return asset_storage.claim(root, ledger.BASE, create=True)


@_music_errors
def render(project_dir, route_id, *, mode="song", seed=None, confirm_original=False,
           accept_license=False, guard=None, on_submit=None, api=None):
    need(confirm_original is True, "生成前须确认仅使用原创或已获授权的歌词与曲风描述")
    need(accept_license is True, "生成前须确认已核对所选模型的许可及用途")
    root = asset_storage.root_path(project_dir)
    with _claim(root) as acquired:
        need(acquired, "同一工程有音乐操作正在运行")
        project, _ = ledger.project(root)
        cid = ledger.uid()
        p, seed, graph, recipe = _recipe(project, route_id, mode, seed, comfy_api.output_prefix(cid), randomize=True)
        if guard:
            guard()
        prior = ledger.ids(root)
        attempt_count = 0
        reusable = None
        p_sha = ledger.sha_object(p)
        for old_id in prior:
            row, start, _, _ = _candidate(root, old_id, project)
            need(row["state"] not in ("submitted", "unconfirmed"),
                 f"原音乐作业 {old_id} 仍未确认，须先恢复；不可重复提交")
            if start.get("intent_sha256") == p_sha:
                attempt_count += 1
                if row.get("recipe_sha256") == recipe and row["state"] == "ready" and not row["stale"]:
                    # The exact seed/recipe is already a usable candidate.
                    ledger.verify_audio(root, row["relpath"], row["sha256"])
                    if p.get("lora") is None:
                        return row
                    reusable = row
        if reusable is None:
            need(len(prior) < ledger.MAX_CANDIDATES and attempt_count < ledger.MAX_ATTEMPTS,
                 "音乐候选或当前路线配方的尝试预算已用完")
        api = api if api is not None else comfy_api.LocalMusicClient()
        capabilities = api.capabilities()
        adapt_output(graph, capabilities)
        validate_live(graph, capabilities)
        api.check_output()
        lora_proof = _verify_lora(api, p)
        if reusable is not None:
            need(lora_proof == reusable.get("lora_evidence"), "当前 LoRA/基座与原始候选凭据不一致")
            return reusable

        def current_guard():
            if guard:
                guard()
            live, _ = ledger.project(root)
            need(ledger.sha_object(intent(live, route_id, mode)) == p_sha, "音乐配置已变更，请重新预检")

        current_guard()
        start = {"candidate_id": cid, "route_id": route_id, "mode": mode, "seed": seed,
                 "recipe_sha256": recipe, "intent_sha256": p_sha, "requested_seconds": p["duration"],
                 "original_confirmed": True, "license_accepted": ROUTES[route_id].license_url}
        if lora_proof is not None:
            start.update(lora=p["lora"], lora_evidence=lora_proof)
        base = ledger.base(cid)
        ledger.write(root, base + "/start.json", start, guard=current_guard)
        dispatch = comfy_api.dispatch_binding(start, graph, api.identity)
        ledger.write(root, base + "/dispatch.json", dispatch, guard=current_guard)
        # No mutation or retry after intent except the original request. If a
        # crash occurs before the accepted receipt, the history command can
        # prove the exact original graph (including a random output nonce).
        try:
            prompt = comfy_api.job_id(api.submit(graph))
        except Exception as exc:
            rejected = comfy_api.confirmed_rejection(exc)
            if rejected is None:
                raise
            result = {"candidate_id": cid, "state": "failed", "start_sha256": ledger.sha_object(start),
                      "pending_sha256": comfy_api.pending_hash(dispatch, None),
                      "reason": "ComfyUI 已明确拒绝工作流校验，未进入队列",
                      "rejection": rejected}
            ledger.write(root, base + "/result.json", result)
            return _candidate(root, cid, ledger.project(root)[0])[0]
        accepted = dispatch | {"prompt_id": prompt}
        ledger.write(root, base + "/submitted.json", accepted)
        if on_submit:
            on_submit({"candidate_id": cid, "state": "submitted", "prompt_id": prompt,
                       "graph_sha256": accepted["graph_sha256"]})
        history = api.wait(prompt)
        _finish(root, start, accepted, history, api, guard)
        return _candidate(root, cid, ledger.project(root)[0])[0]


@_music_errors
def recover(project_dir, candidate_id, *, guard=None, api=None):
    root = asset_storage.root_path(project_dir)
    with _claim(root) as acquired:
        need(acquired, "同一工程有音乐操作正在运行")
        project, _ = ledger.project(root)
        row, start, dispatch, accepted = _candidate(root, candidate_id, project)
        if row["state"] in ("ready", "failed", "abandoned", "interrupted"):
            return row
        api = api if api is not None else comfy_api.LocalMusicClient()
        need(api.identity == dispatch["backend"], "须恢复到原本地 ComfyUI 端点，不能改用其他服务器")
        if guard:
            guard()
        if accepted:
            history = api.lookup(accepted["prompt_id"])
        else:
            history = None
            matches = []
            for job, entry in api.recent().items():
                try:
                    trial = dispatch | {"prompt_id": comfy_api.job_id(job)}
                    comfy_api.history_status(entry, trial)
                except MusicError:
                    continue
                matches.append((trial, entry))
            need(len(matches) <= 1, "无法唯一确认原始音乐请求，不做恢复或重发")
            if matches:
                accepted, history = matches[0]
                ledger.write(root, ledger.base(candidate_id) + "/submitted.json", accepted)
        if history is not None:
            api.check_output()
            _finish(root, start, accepted, history, api, guard)
        return _candidate(root, candidate_id, ledger.project(root)[0])[0]


def _abandon_reason(reason):
    need(isinstance(reason, str) and 0 < len(reason.strip()) <= 300 and len(reason) <= 300
         and all(ord(ch) >= 32 and ord(ch) != 127 for ch in reason),
         "必须提供非空的人工终止原因（不超过 300 字符，无控制字符）")
    return reason.strip()


@_music_errors
def abandon(project_dir, candidate_id, expected_pending_sha256, *, checked_queue_history=False, reason="", guard=None):
    """Explicit local acknowledgement, never cancel or resend the remote job.

    The operator must first examine the original queue and history and accept
    that its final remote state may be unknown. The exact pending evidence is
    CAS-bound so a late recovered ID cannot be silently retired.
    """
    need(checked_queue_history is True, "必须确认已核对原 ComfyUI 队列和历史；仅终止本地跟踪，不能取消远端作业")
    reason = _abandon_reason(reason)
    expected = ledger.digest(expected_pending_sha256)
    root = asset_storage.root_path(project_dir)
    with _claim(root) as acquired:
        need(acquired, "同一工程有音乐操作正在运行")
        project, _ = ledger.project(root)
        row, start, dispatch, accepted = _candidate(root, candidate_id, project)
        need(row["state"] in ("submitted", "unconfirmed") and row.get("pending_sha256") == expected,
             "原音乐提交凭据已变化或已有结果；请重新核查")
        data = {"candidate_id": candidate_id, "state": "abandoned", "start_sha256": ledger.sha_object(start),
                "pending_sha256": expected, "previous_state": row["state"], "checked_queue_history": True,
                "reason": reason, "prompt_id": accepted["prompt_id"] if accepted else None,
                "graph_sha256": dispatch["graph_sha256"], "acknowledged_at": datetime.now(timezone.utc).isoformat()}
        ledger.write(root, ledger.base(candidate_id) + "/result.json", data, guard=guard)
        return _candidate(root, candidate_id, project)[0]


@_music_errors
def import_audio(project_dir, path, expected_sha256, *, authorized=False, mode="song", guard=None):
    need(authorized is True, "导入前须确认拥有该本地音频的使用授权")
    need(mode in MODES, "无效的音频用途")
    root = asset_storage.root_path(project_dir)
    path = asset_storage.relative(path)
    need(not path.casefold().startswith(ledger.BASE + "/"), "不能重新导入音乐候选或工作账本路径")
    with _claim(root) as acquired:
        need(acquired, "同一工程有音乐操作正在运行")
        project, _ = ledger.project(root)
        candidates = ledger.ids(root)
        ledger.digest(expected_sha256)
        data, suffix, sha = ledger.input_audio(root, path, expected_sha256)
        for candidate in candidates:
            row, start, _, _ = _candidate(root, candidate, project)
            if start["route_id"] == "imported" and row["state"] == "ready" and row["sha256"] == sha and row["mode"] == mode:
                ledger.verify_audio(root, row["relpath"], sha)
                return row
        need(len(candidates) < ledger.MAX_CANDIDATES, "音乐候选上限已用完")
        cid = ledger.uid()
        start = {"candidate_id": cid, "route_id": "imported", "mode": mode,
                 "authorized": True, "source_relpath": path, "source_sha256": sha}
        # Validate before writing an initial record (invalid imports don't
        # exhaust the bounded candidate budget).
        metadata = ledger.inspect_bytes(data, suffix)
        if guard:
            guard()
        result = {"candidate_id": cid, "state": "ready", "start_sha256": ledger.sha_object(start),
                  "relpath": ledger.candidate_path(cid, suffix), **metadata}
        ledger.write(root, ledger.base(cid) + "/start.json", start, guard=guard)
        target = result["relpath"]
        ledger.path(root, target, mkdir=True)
        asset_storage.publish(root, target, data, guard=guard)
        ledger.write(root, ledger.base(cid) + "/result.json", result, guard=guard)
        return _candidate(root, cid, project)[0]


@_music_errors
def approve(project_dir, candidate_id, expected_sha256, *, replace=False, expected_approval_id=None, guard=None):
    root = asset_storage.root_path(project_dir)
    with _claim(root) as acquired:
        need(acquired, "同一工程有音乐操作正在运行")
        project, _ = ledger.project(root)
        row, _, _, _ = _candidate(root, candidate_id, project)
        need(row["state"] == "ready" and row["sha256"] == ledger.digest(expected_sha256),
             "只能批准当前确切、已就绪的音轨")
        need(not row["stale"], "音乐配置已变更，不能批准旧候选")
        need(row["mode"] != "sfx", "音效候选不可作为主音轨")
        ledger.verify_audio(root, row["relpath"], row["sha256"])
        current = ledger.selection(root)
        old_id = current["approval_id"] if current else None
        if expected_approval_id is not None:
            need(ledger.candidate_id(expected_approval_id) == old_id, "当前音乐定稿已变化，请重新加载")
        if current and current["candidate_id"] == candidate_id and current["candidate_sha256"] == expected_sha256:
            return _selected(root, project, current)
        need(not current or replace is True and expected_approval_id == old_id,
             "覆盖定稿需显式 --replace 及当前 approval_id；相关时间轴与镜头审批将失效")
        new = {"approval_id": ledger.uid(), "candidate_id": candidate_id, "candidate_sha256": row["sha256"],
               "previous_approval_id": old_id}

        def verify():
            if guard:
                guard()
            live, _ = ledger.project(root)
            _selected(root, live, new)

        ledger.write(root, f'{ledger.BASE}/approvals/{new["approval_id"]}.json', new, guard=verify)
        ledger.activate(root, new, verify)
        return _selected(root, project, new)
