"""Versioned phase progression and immutable storyboard-source evidence."""
from __future__ import annotations

from copy import deepcopy
import json
import os
import tempfile

from ai_studio.core.asset_tasks.gate import load_project
from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.project import decision as delegation
from . import pipeline as p

DIRECTOR_DIR = "output/production/director"
PROJECT_CLAIM = "output/workbench/jobs"
REGISTRY_CLAIM = "output/asset_tasks/registry"
_MAX_PHASE_JSON = 16 << 20


def settings(project):
    prod = project.get("production") or {}
    if not isinstance(prod, dict) or "director" not in prod:
        return None
    spec = prod["director"]
    if (not isinstance(spec, dict) or spec.get("schema_version") != 1
            or type(spec["schema_version"]) is not int
            or spec.get("phase") not in {"stills", "video"}
            or not isinstance(spec.get("video_workflow"), str) or not spec["video_workflow"]
            or set(spec) - {"schema_version", "phase", "video_workflow", "frames_id", "qwen_research_only", "pika_attention_backend", "pika_portrait_size", "video_overrides", "video_carry_forward"}
            or type(spec.get("qwen_research_only", False)) is not bool
            or (spec["phase"] == "stills" and "frames_id" in spec)):
        raise p.Blocked("无效的 production.director 阶段配置")
    kind = prod.get("kind")
    if "pika_attention_backend" in spec and (spec["pika_attention_backend"] != "lowvram-8"
            or spec["phase"] != "video" or spec["video_workflow"] != "pika-dialogue-take"
            or not (kind == "mv" or kind == "comic" and spec.get("pika_portrait_size") == [480, 864])):
        raise p.Blocked("lowvram-8 requires MV Pika or an explicit portrait-adapted comic video")
    if "pika_portrait_size" in spec and (spec["phase"] != "video" or kind not in {"comic", "mv"}
            or spec["video_workflow"] != "pika-dialogue-take"
            or spec.get("pika_attention_backend") != "lowvram-8"
            or spec["pika_portrait_size"] != [480, 864]
            or [prod.get("width"), prod.get("height")] != spec["pika_portrait_size"]):
        raise p.Blocked("portrait resize requires an explicitly configured MV/comic 480x864 Pika video phase with lowvram-8")
    flow, assets = prod.get("flow"), prod.get("asset_tasks")
    if (prod.get("enabled") is not True or kind not in {"mv", "comic"}
            or not isinstance(flow, dict) or flow.get("enabled") is not True
            or flow.get("mode") != ("mv" if kind == "mv" else "animation")
            or not isinstance(assets, dict) or assets.get("enabled") is not True):
        raise p.Blocked("统一导演台须启用匹配类型的 production.flow 和正式素材 DAG")
    if spec["phase"] == "video":
        p._id(spec.get("frames_id"), 64, "frames_id")
    _validate_video_revision(project, spec)
    return spec


VIDEO_ONLY_FIELDS = ("pika_attention_backend", "pika_portrait_size", "video_overrides", "video_carry_forward")


def _validate_video_revision(project, spec):
    fields = ("video_overrides", "video_carry_forward")
    if not any(key in spec for key in fields):
        return
    if spec["phase"] != "video" or spec["video_workflow"] != "pika-dialogue-take":
        raise p.Blocked("video revisions are restricted to the Pika video phase")
    shots = project.get("shots")
    if not isinstance(shots, list) or any(not isinstance(row, dict) or type(row.get("shot_id")) is not int for row in shots):
        raise p.Blocked("invalid shot list for video revision")
    known = {str(row["shot_id"]) for row in shots}
    for field in fields:
        if field not in spec:
            continue
        mapping = spec[field]
        if not isinstance(mapping, dict) or not mapping or not set(mapping) <= known:
            raise p.Blocked("video revision requires nonempty known canonical shot IDs")
        for value in mapping.values():
            if not isinstance(value, dict) or not value:
                raise p.Blocked("invalid video revision")
            if field == "video_overrides":
                if set(value) - {"motion", "seed"}:
                    raise p.Blocked("only alternate motion/seed may override a video shot")
                if "motion" in value and (not isinstance(value["motion"], str) or not 0 < len(value["motion"].strip()) <= 8192):
                    raise p.Blocked("invalid alternate video motion")
            else:
                if set(value) != {"plan_id", "attempt_id", "graph_sha256", "seed", "artifact_sha256", "result_sha256", "review"}:
                    raise p.Blocked("video carry-forward requires original plan, attempt, graph/clip/result hashes, seed and explicit GO review")
                for key, length in (("plan_id",64),("attempt_id",32),("graph_sha256",64),("artifact_sha256",64),("result_sha256",64)):
                    p._id(value[key], length, key)
                review = value["review"]
                if (not isinstance(review,dict) or set(review) not in ({"conclusion","notes","basis"},{"conclusion","notes","record_sha256"})
                        or review["conclusion"]!="go" or not isinstance(review["notes"],list)
                        or len(review["notes"])!=(1 if "record_sha256" in review else 2)
                        or any(not isinstance(note,str) or not 0<len(note.strip())<=4096 for note in review["notes"])):
                    raise p.Blocked("carry-forward requires exact GO review record or two explicit positive review notes")
                if "record_sha256" in review:
                    p._id(review["record_sha256"],64,"visual QC record SHA")
                elif review["basis"]!="new-explicit-review" or review["notes"][0].strip()==review["notes"][1].strip():
                    raise p.Blocked("no original QC record: explicit new review required, not historical dual approval")
            if "seed" in value and (type(value["seed"]) is not int or not 0 <= value["seed"] < (1 << 48)):
                raise p.Blocked("video seed must be an unsigned 48-bit integer")
    if set(spec.get("video_overrides", {})) & set(spec.get("video_carry_forward", {})):
        raise p.Blocked("video overrides and carry-forward must be disjoint")


def _nonphase_hash(project):
    data = dict(project)
    data["production"] = {k: v for k, v in project["production"].items() if k != "director"}
    return p._sha(p._bytes(data))


def _manifest_path(ident):
    return f"{DIRECTOR_DIR}/frames/{p._id(ident, 64, 'frames_id')}.json"


def _approved_review(root, pid):
    """Authenticate the frozen still plan and its explicitly approved preview."""
    folder = f"output/production/reviews/{p._id(pid, 64, 'plan_id')}"
    raw = storage.bounded(root, f"{folder}/plan.json", _MAX_PHASE_JSON)
    plan = json.loads(raw)
    expected = p._sha(p._bytes({k: v for k, v in plan.items() if k != "plan_id"}))
    if expected != pid or plan.get("plan_id") != pid or plan.get("status") != "ready" or p._bytes(plan) != raw:
        raise p.Blocked("正式首帧计划已损坏")
    page = storage.bounded(root, f"{folder}/index.html", 64 << 20)
    approved = storage.bounded(root, f"{folder}/approval.json", 4096)
    binding = {"plan_id": pid, "page_sha256": p._sha(page), "plan_sha256": p._sha(raw)}
    try:
        fields = delegation.check_approval_fields(root, json.loads(approved), binding,
                                                  "approve_plan", "explicit-human-approval")
        if approved != p._bytes(binding | fields):
            raise p.Blocked("正式首帧计划审核记录已更改")
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        raise p.Blocked("正式首帧计划审核记录已更改") from exc
    return plan


def frame_snapshot(root, project, spec):
    if spec is None or spec["phase"] != "video":
        return None
    if settings(project) != spec:
        raise p.Blocked("video settings differ from current project")
    ident = spec["frames_id"]
    # This explicit video-only choice never alters the frozen still selection;
    # all other director fields and every non-director project field remain pinned.
    source_spec={k:v for k,v in spec.items() if k not in VIDEO_ONLY_FIELDS}
    record = storage.document(root, _manifest_path(ident))
    if (p._sha(p._bytes(record)) != ident or record.get("schema_version") not in (1, 2)
            or record.get("project_config_sha256") != _nonphase_hash(project)
            or source_spec != {**record.get("stills_director", {}), "phase": "video", "frames_id": ident}):
        raise p.Blocked("选定的首帧与当前导演项目不匹配，请 reopen 并重新审核")
    plan = _approved_review(root, record["still_plan_id"])
    if plan.get("director_phase") != "stills" or plan.get("production_flow") is None:
        raise p.Blocked("首帧审核计划不来自同一导演生产流程")
    rows = {row["shot_id"]: row for row in plan["shots"]}
    frames = record.get("selection")
    if not isinstance(frames, list) or len(frames) != len(rows):
        raise p.Blocked("正式首帧选择缺项")
    try:
        fields = delegation.check_approval_fields(
            root, record, {"plan_id": record["still_plan_id"], "selection": frames},
            "select_stills", "explicit-human-storyboard-selection")
        version = 2 if "decision_ref" in fields else 1
        if record.get("schema_version") != version:
            raise p.Blocked("首帧决策版本不匹配")
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        raise p.Blocked("正式首帧选择决策已更改") from exc
    from .still_adoption import adopted_stills
    adopted=adopted_stills(root,plan,only_ids={item['shot_id'] for item in frames if 'adoption' in item},
                           _frozen_selection=True)
    chosen = {}
    for item in frames:
        sid = p._shot_id(item["shot_id"])
        aid = p._id(item["attempt_id"], 32, "attempt_id")
        if sid in chosen or sid not in rows or item["artifact"].get("kind") != "image":
            raise p.Blocked("正式首帧选择无效")
        chosen[sid] = item
        # History is checked again at each dispatch; no editable path can replace
        # evidence sealed for the accepted attempt and approved still plan.
        candidates = p._receipts(root, plan["plan_id"], sid)
        if 'adoption' in item:
            match=adopted.get(sid)
            if (match is None or match['attempt_id']!=aid or match['adoption']!=item['adoption']):
                raise p.Blocked('正式首帧选择的采用证据不符')
        else:
            match = next((c for c in candidates if c["attempt_id"] == aid and c["status"] == "rendered"), None)
        if (match is None or match.get("route_id") != rows[sid]["route"]["route_id"]
                or match.get("artifact") != item["artifact"]):
            raise p.Blocked("正式首帧选择与原渲染收据不符")
    carry_recipes = {}
    old_plans = {}
    for sid, pin in spec.get("video_carry_forward", {}).items():
        pid = pin["plan_id"]
        if pid not in old_plans:
            old_plans[pid] = _approved_review(root,pid)
        old = old_plans[pid]
        if (old.get("director_phase") != "video" or sid in old.get("video_carry_forward", {})
                or old.get("director_storyboard") != {"frames_id":ident,"still_plan_id":plan["plan_id"]}):
            raise p.Blocked("carry-forward must point to an original Pika plan with the same frozen stills")
        route = p._select(old,int(sid))["route"]
        if route.get("render_mode") != "pika-dialogue-take":
            raise p.Blocked("carry-forward supports only original Pika video candidates")
        carry_recipes[sid] = route.get("pika_recipe_override")
    return {"id": ident, "record": record, "plan": plan, "rows": rows, "chosen": chosen,
            **({"carry_recipes":carry_recipes} if carry_recipes else {})}


def frozen_visual_flow(snapshot, flow):
    """Keep a verified legacy comic's frozen visual contract byte-compatible.

    Older still plans included an approved instrumental in the visual flow.
    Retain that historical metadata only when it is the sole difference. It is
    not authorization to use that music: composition checks the current audio
    selection separately. MV, timing, dialogue, and all other fields stay strict.
    """
    if snapshot is None or not isinstance(flow, dict):
        return flow
    historical = snapshot["plan"].get("production_flow")
    if not isinstance(historical, dict) or historical.get("mode") != "animation":
        return flow
    track = historical.get("background_music")
    if (flow.get("mode") != "animation" or "background_music" not in flow
            or flow["background_music"] is not None or not isinstance(track, dict)
            or track.get("mode") != "instrumental"
            or set(track) != {"candidate_id", "relpath", "sha256", "duration", "route_id", "mode", "approval_id"}
            or "soundtrack_mode" in historical or "soundtrack_mode" in flow):
        return flow
    compatible = {**flow, "background_music": track}
    return compatible if compatible == historical else flow


def chosen_source(root, shot, assets, snapshot, flow):
    """Prove only the frozen render carries forward the still-phase constraints."""
    from .assets import _read_image
    sid = shot["shot_id"]
    old_route = snapshot["rows"][sid]["route"]
    old_workflow = snapshot["rows"][sid]["assets"]
    old_timing = old_route["timing"]
    if (snapshot["plan"]["production_flow"] != frozen_visual_flow(snapshot, flow) or old_workflow != assets
            or snapshot["rows"][sid]["shot_sha256"] != p._sha(p._bytes(shot))):
        raise p.Blocked("歌曲、正式时间轴或首帧素材已有变化；请 reopen 并重新审核")
    content = snapshot["chosen"][sid]["artifact"]
    path = storage.checked(root, content["path"])
    if path.stat().st_nlink != 1:
        raise p.Blocked("批准首帧不得为硬链接")
    source = _read_image(root, {"path": content["path"], "sha256": content["sha256"],
                                "approved": True}, "source", require_upright=True)
    return {**source, "role": "storyboard_frame", "frames_id": snapshot["id"],
            "still_plan_id": snapshot["plan"]["plan_id"],
            "attempt_id": snapshot["chosen"][sid]["attempt_id"],
            "approved_frames": old_timing["frames"],
            **({'adoption':snapshot['chosen'][sid]['adoption']} if 'adoption' in snapshot['chosen'][sid] else {})}


def selected_attempts(root, project, plan, selection, kind, contracts, *, partial=False, visual_proofs=None):
    if not isinstance(selection, dict):
        raise p.Blocked("必须明示每个镜号对应的已检查候选尝试 ID")
    expected = {str(row["shot_id"]) for row in plan["shots"]}
    if partial:
        if kind != "video" or not selection or not set(selection) <= expected:
            raise p.Blocked("增量审片须选择当前计划的一个或多个已生成视频镜头")
    elif set(selection) != expected:
        raise p.Blocked("必须为当前计划每个镜头各选择一个候选")
    from .video_adoption import adopted_candidates
    adopted=adopted_candidates(root,project,plan, only_ids={int(sid) for sid in selection}) if partial else adopted_candidates(root,project,plan)
    out = []
    for row in plan["shots"]:
        sid = row["shot_id"]
        if partial and str(sid) not in selection:
            continue
        aid = p._id(selection[str(sid)], 32, "attempt_id")
        attempts = p._receipts(root, plan["plan_id"], sid)
        imported=adopted.get(sid)
        if str(sid) in plan.get("video_carry_forward", {}) and (imported is None or attempts):
            raise p.Blocked("carried video requires its exact original adopted candidate")
        candidate = next((c for c in attempts if c["attempt_id"] == aid and c["status"] == "rendered"), None)
        if candidate is None and imported is not None and imported['attempt_id']==aid:
            candidate=imported
        if candidate is None and kind == "video" and imported is None:
            from .layer_candidates import get
            candidate = get(root, plan, row, attempts, aid)
        if (candidate is None or candidate.get("route_id") != row["route"]["route_id"]
                or candidate["artifact"]["kind"] != kind):
            raise p.Blocked(f"镜 {sid} 的候选不属于当前已批准的 {kind} 路线")
        artifact = candidate["artifact"]
        path = storage.checked(root, artifact["path"])
        if path.stat().st_nlink != 1:
            raise p.Blocked(f"镜 {sid} 候选不能是硬链接")
        p._artifact(root, artifact)
        if any(a["status"] in {"submitted", "unconfirmed"} for a in attempts):
            raise p.Blocked(f"镜 {sid} 还有未解决的原作业；请先恢复或核验，不重复提交")
        report = p._inspect(root, project, row, ([imported] if imported else [])+attempts, candidate, contracts.get(sid))
        if report["status"] not in {"pass", "needs_review"} or report["metrics"]["objective_status"] != "pass":
            failing = [c["message"] for c in report["checks"] if c["status"] in {"blocked", "failed", "needs_review"}]
            raise p.Blocked(f"镜 {sid} 技术质检未通过：" + "；".join(failing))
        if visual_proofs is not None:
            from .visual_review import visual_go_proof
            proof = visual_go_proof(root, plan, row, candidate, verified_adoption=(candidate is imported and imported is not None))
            if proof is None:
                raise p.Blocked(f"镜 {sid} 缺少正式视觉 GO：需实际双审且后期已完成")
            visual_proofs.append(proof)
        out.append({"shot_id": sid, "attempt_id": aid, "artifact": artifact,
                    **{k: candidate[k] for k in ("adoption", "layer") if k in candidate}})
    return out


def _replace_project(root, raw, project, guard):
    backup = f"{DIRECTOR_DIR}/project_backups/{p._sha(raw)}.project.json"
    storage.publish(root, backup, raw, guard=guard)
    data = (json.dumps(project, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    if raw.startswith(b"\xef\xbb\xbf"):
        data = b"\xef\xbb\xbf" + data
    tmp = None
    path = storage.checked(root, "project.json")
    try:
        with tempfile.NamedTemporaryFile(dir=root, prefix=".director-project-", delete=False) as stream:
            tmp = stream.name
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        guard()
        os.replace(tmp, path)
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
    if load_project(root)[2] != data:
        raise p.Blocked("工程改写后检测到并发编辑；请查看原始工程备份")
    return {"project_revision": p._sha(data), "project_backup": backup}


def selection_binding(project_dir, plan_id, selection):
    """Read-only exact selected still receipt/bytes and objective QC binding."""
    root = storage.root_path(project_dir)
    contracts = {}
    _, project, plan = p._context(root, _image_contracts=contracts, _reuse_asset_snapshot=True)
    spec = settings(project)
    if spec is None or spec["phase"] != "stills":
        raise p.Blocked("先选择统一导演台首帧阶段")
    p._match(plan, plan_id)
    p._review(root, plan, "check")
    return {"plan_id": plan_id, "selection": selected_attempts(root, project, plan, selection, "image", contracts)}


def advance(project_dir, plan_id, selection, *, decision_ref=None):
    """Explicit selection of stills, then switch to video planning."""
    root = storage.root_path(project_dir)
    with storage.claim(root, PROJECT_CLAIM, create=True) as idle, storage.claim(root, REGISTRY_CLAIM, create=True) as writer:
        if not idle or not writer:
            raise p.Blocked("工作台任务或素材登记正在执行")
        _, _, raw = load_project(root)
        contracts = {}
        _, project, plan = p._context(root, _image_contracts=contracts, _reuse_asset_snapshot=True)
        spec = settings(project)
        if spec is None or spec["phase"] != "stills":
            raise p.Blocked("先选择统一导演台首帧阶段")
        p._match(plan, plan_id)
        p._review(root, plan, "check")
        selected = selected_attempts(root, project, plan, selection, "image", contracts)
        binding = {"plan_id": plan_id, "selection": selected}
        fields = delegation.approval_fields(root, binding, "select_stills",
                                             "explicit-human-storyboard-selection", decision_ref)
        record = {"schema_version": 2 if decision_ref is not None else 1,
                  "project_config_sha256": _nonphase_hash(project),
                  "stills_director": spec, "still_plan_id": plan_id, "selection": selected, **fields}
        ident = p._sha(p._bytes(record))

        def guard():
            if decision_ref is not None:
                delegation.require_action(root, decision_ref["run_id"], "select_stills", binding)
                delegation.verify_decision(root, decision_ref, action="select_stills", binding=binding)
            if load_project(root)[2] != raw or p.plan_project(root)["plan_id"] != plan_id:
                raise p.Blocked("首帧、音轨、时间轴或工程已发生变化；请重新审核")
            from .still_adoption import adopted_stills
            adopted=adopted_stills(root,plan,only_ids={item['shot_id'] for item in selected if 'adoption' in item})
            for item in selected:
                p._artifact(root, item["artifact"])
                if 'adoption' in item:
                    actual=adopted.get(item['shot_id'])
                    if (actual is None or actual['attempt_id']!=item['attempt_id']
                            or actual['artifact']!=item['artifact'] or actual['adoption']!=item['adoption']):
                        raise p.Blocked('首帧采用证据已变化')

        storage.publish(root, _manifest_path(ident), p._bytes(record), guard=guard)
        updated = deepcopy(project)
        updated["production"]["director"] = {**spec, "phase": "video", "frames_id": ident}
        return {"status": "advanced", "phase": "video", "frames_id": ident,
                **_replace_project(root, raw, updated, guard)}


def reopen(project_dir, project_revision):
    """Explicit revision-bound return to still planning; keep previous evidence."""
    root = storage.root_path(project_dir)
    with storage.claim(root, PROJECT_CLAIM, create=True) as idle, storage.claim(root, REGISTRY_CLAIM, create=True) as writer:
        if not idle or not writer:
            raise p.Blocked("工作台任务或素材登记正在执行")
        _, project, raw = load_project(root)
        spec = settings(project)
        if spec is None or spec["phase"] != "video":
            raise p.Blocked("当前不是导演台视频阶段")
        if p._id(project_revision, 64, "project_revision") != p._sha(raw):
            raise p.Blocked("工程已变化；先取得当前版本再显式返回首帧")
        updated = deepcopy(project)
        updated["production"]["director"] = {k: v for k, v in spec.items() if k not in ("frames_id", *VIDEO_ONLY_FIELDS)} | {"phase": "stills"}

        def guard():
            if load_project(root)[2] != raw:
                raise p.Blocked("工程并发编辑；请重试")

        return {"status": "reopened", "phase": "stills", **_replace_project(root, raw, updated, guard)}
