"""Current formal production review and immutable attempt receipts."""

from collections import Counter
from functools import lru_cache
from pathlib import Path
import json
import re

from . import paths
from .states import _ERRORS, _blocked, _hash, _path_value


def saved_plan(root, revision):
    """Only a unique, intact review for the exact project revision is current."""
    from ai_studio.core.production import pipeline

    base = "output/production/reviews"
    try:
        folder, _ = paths.checked(root, base, directory=True)
    except FileNotFoundError:
        return None
    match = None
    budget = 32 << 20
    for entry in paths.children(folder, limit=128):
        if not _hash(entry.name):
            continue
        rel = f"{base}/{entry.name}/plan.json"
        try:
            budget -= paths.checked(root, rel)[1].st_size
        except FileNotFoundError:
            continue
        if budget < 0:
            raise ValueError("计划记录超过读取上限")
        plan, _ = paths.document(root, rel)
        if plan.get("project_sha256") != revision:
            continue
        if match is not None:
            raise ValueError("当前版本有多份计划，无法确定选用记录")
        body = {k: v for k, v in plan.items() if k != "plan_id"}
        if plan.get("plan_id") != entry.name or pipeline._sha(pipeline._bytes(body)) != entry.name:
            raise ValueError("已保存的计划与摘要不匹配")
        match = plan
    return match


def _check_video_workflows(root, spec, plan):
    """Compare each recorded video workflow once without rebuilding the plan."""
    pins = {(row["route"]["workflow_id"], row["route"]["workflow_sha256"]) for row in plan["shots"]}
    for wid, digest in pins:
        if wid == "pika-dialogue-take":
            from ai_studio.core.comfy.runner import video_dialogue as take
            template = {take._TEMPLATE_SHA: take._TEMPLATE, take._LANDSCAPE_SHA: take._LANDSCAPE,
                        take._LANDSCAPE_LOWVRAM_SHA: take._LANDSCAPE_LOWVRAM,
                        take._PORTRAIT_LOWVRAM_SHA: take._PORTRAIT_LOWVRAM}[digest]
            current = take._hash(take._json(json.loads(take._read(template, 2 << 20))))
        else:
            current = paths.file_digest(root, spec["workflows"][wid]["path"], limit=2 << 20)
        if current != digest:
            raise ValueError("视频工作流与已保存的计划不匹配")


def _production_card(row):
    route = row.get("route", {})
    assets = row.get("assets", {})
    review_assets = {
        key: assets.get(key) for key in ("source", "refs", "controls", "mask", "tail")
        if key in assets
    }
    return {"shot_id": row["shot_id"], "status": row["status"],
            "blocked_reasons": row.get("blocked_reasons", []),
            "media_type": route.get("media_type"), "workflow_id": route.get("workflow_id"),
            "route_id": route.get("route_id"),
            "timing": route.get("timing"), "render_mode": route.get("render_mode"),
            "director_source_bound": bool(route.get("director_source")), "review_assets": review_assets,
            "visual_review_route": {k: route[k] for k in ("route_id", "director_source", "render_frames", "timing") if k in route}}


def production_inputs(shot):
    """Carry forward the director phase's real selected image/tail/audio pins."""
    assets, route = shot["assets"], shot.get("route", {})
    for pin in [route.get("director_source") or assets.get("source"), *assets.get("refs", []),
                *assets.get("controls", {}).values(), assets.get("mask"),
                route.get("director_tail") or assets.get("tail")]:
        if pin:
            yield "image", pin
    guide = route.get("audio_guide")
    if isinstance(guide, dict) and guide.get("audio"):
        yield "audio", guide["audio"]


def _production_evidence(plan, media):
    assets = {}
    facts = []
    for shot in plan["shots"]:
        facts.append({key: shot[key] for key in ("shot_id", "shot_sha256", "shot", "route",
                                               "formal_storyboard", "dialogue") if key in shot})
        for kind, item in production_inputs(shot):
            rel, sha = item["path"], item["sha256"]
            assets[(rel, sha)] = {"path": rel, "sha256": sha, "kind": kind, "name": Path(rel).name,
                                  "binding": item.get("binding")}
    return {
        "complete": all(_path_value(media, rel, sha) for rel, sha in assets),
        "media": [assets[key] for key in sorted(assets) if _path_value(media, *key)],
        "facts": {"plan_id": plan["plan_id"], "project_sha256": plan["project_sha256"],
                  "shots": facts, "source_media_count": len(assets),
                  **{key: plan[key] for key in ("camera_sequence_review", "continuity_review", "drama_review",
                      "dialogue_review", "asset_task_review", "production_flow") if key in plan}},
    }


def _recorded_video_adoptions(root, plan, cards, pipeline):
    """Join saved carry-forward pins to their original receipts, never admit a take."""
    from ai_studio.core.production.director_phase import _approved_review
    from ai_studio.core.production.still_adoption import _checked_manifest

    pins = plan.get("video_carry_forward") or {}
    if not pins:
        return
    pid = plan["plan_id"]
    for key in pins:
        cards[int(key)]["candidate_status"] = "adoption_required"
    manifest = _checked_manifest(root, plan)
    if manifest is None:
        return
    if {str(entry["shot_id"]) for entry in manifest["entries"]} != set(pins):
        raise ValueError("视频沿用清单与当前计划不匹配")
    approvals = {pid: paths.document(root, f"output/production/reviews/{pid}/approval.json")[1]}
    sources = {}
    rows = {row["shot_id"]: row for row in plan["shots"]}
    for entry in manifest["entries"]:
        sid = entry["shot_id"]
        pin, card = pins[str(sid)], cards[sid]
        source, take = pin["plan_id"], pin["attempt_id"]
        try:
            if source not in sources:
                original = _approved_review(root, source)
                approvals[source] = paths.document(root, f"output/production/reviews/{source}/approval.json")[1]
                sources[source] = {row["shot_id"]: row for row in original["shots"]}
            rel = f"output/production/attempts/{source}/{sid}/{take}/result.json"
            _, digest = paths.document(root, rel, limit=1 << 20)
            if (source == pid or card.get("attempt_count") or sources[source].get(sid) != rows[sid]
                    or entry["pin"] != pin or entry["source_plan_id"] != source or entry["attempt_id"] != take
                    or entry["source_approval_sha256"] != approvals[source] or entry["target_approval_sha256"] != approvals[pid]
                    or entry["row_sha256"] != pipeline._sha(pipeline._bytes(rows[sid]))
                    or entry["route_id"] != card["route_id"] or entry["artifact"]["kind"] != "video"
                    or entry["artifact"]["sha256"] != pin["artifact_sha256"] or not _hash(entry["qc_sha256"])
                    or digest != pin["result_sha256"] or digest != entry["result_sha256"]):
                raise ValueError("视频沿用记录与原候选不匹配")
            card.update(candidate=entry["artifact"], attempt_id=take, candidate_status="needs_human_qc",
                        adoption={"adoption_id": manifest["adoption_id"], "source_plan_id": source})
        except _ERRORS:
            card.update(candidate_status="invalid_or_unchecked", candidate_reason="视频沿用记录缺失或与原候选不匹配")


_LAYER_ROOT = "output/production/layer_candidates"
_LAYER_MEDIA = re.compile(r"output/production/layers/([1-9][0-9]{0,17})/([a-f0-9]{64})/(?:candidate[.]mkv|preview[.]mp4)\Z")

_EDITORIAL_KIND = "editorial-replacement"
_EDITORIAL_MEDIA = re.compile(r"output/production/editorials/([1-9][0-9]{0,17})/([a-f0-9]{64})/candidate[.]mp4\Z")


@lru_cache(maxsize=512)
def _checked_layer_digest(root, rel, digest, version):
    """Legacy or restored media only. Never reuse this cache in production."""
    from ai_studio.core.production.layer_candidates import _pin
    _pin(root, {"path": rel, "sha256": digest})
    if paths._version(paths.checked(root, rel)[1]) != version:
        raise paths.ReadBoundary("分层文件在读取期间变化")


def _observe_pin(root, record, registered):
    rel, digest = paths.relative(record["path"]), record["sha256"]
    path, info = paths.checked(root, rel)
    paths.reject_nested(root, rel)
    if info.st_nlink != 1 or not _hash(digest) or not 0 < info.st_size <= 256 << 20:
        raise paths.ReadBoundary("分层素材无效")
    if registered != [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]:
        _checked_layer_digest(root, rel, digest, paths._version(info))
    return path, {"path": rel, "sha256": digest}


def _derived_view(layer):
    # A public projection is not an author manifest. In particular, do not
    # expose editorial source paths, local job history, or authorization text.
    if layer.get("kind") == _EDITORIAL_KIND:
        from ai_studio.core.production.editorial_candidates import review_binding
        return review_binding(layer)
    return layer


def _editorial_inputs(proof, approved):
    spec = proof["spec"]
    sources = spec["sources"]
    if not isinstance(sources, list) or not 1 <= len(sources) <= 16:
        raise paths.ReadBoundary("整镜返工来源结构无效")
    pins = set()
    for pin in [spec["artifact"], *sources]:
        rel = paths.relative(pin["path"])
        if rel.startswith("source/") or (rel, pin.get("sha256")) in approved:
            pins.add(rel)
    return pins


def layer_observation(root, revision):
    """Observe authored inputs so changes invalidate the cached GO readback."""
    try:
        paths.checked(root, _LAYER_ROOT, directory=True)
    except FileNotFoundError:
        return []
    plan = saved_plan(root, revision)
    if not plan or plan.get("director_phase") != "video":
        return []
    base = f"{_LAYER_ROOT}/{plan['plan_id']}"
    try:
        folder, _ = paths.checked(root, base, directory=True)
    except FileNotFoundError:
        return []
    from ai_studio.core.production.layer_candidates import output_base
    pins = set()
    approved = None
    count = 0
    for shot in paths.children(folder, limit=2048):
        if not re.fullmatch(r"[1-9][0-9]{0,17}", shot.name):
            continue
        sid = int(shot.name)
        for record in paths.children(shot, limit=34):
            if not re.fullmatch(r"[a-f0-9]{32}[.]json", record.name):
                continue
            count += 1
            if count > 2048:
                raise paths.ReadBoundary("分层登记超过观察上限")
            try:
                proof, _ = paths.document(root, f"{base}/{sid}/{record.name}", limit=64 << 10)
                if proof.get("kind") == _EDITORIAL_KIND:
                    if proof["plan_id"] == plan["plan_id"] and proof["shot_id"] == sid:
                        if approved is None:
                            from ai_studio.core.production.editorial_candidates import _approved_sources
                            approved = _approved_sources(plan)
                        pins.update(_editorial_inputs(proof, approved))
                    continue
                layer = output_base(sid, proof["layer_id"])
                applied, sha = paths.document(root, f"{layer}/apply.json", limit=64 << 10)
                if sha == proof["apply_sha256"]:
                    pins.update(paths.relative(applied["recipe"][k]["path"]) for k in ("overlay", "mask"))
            except _ERRORS:
                # The production observation covers changes to the ledger itself.
                # An invalid receipt cannot become a candidate in the projection.
                continue
    return _input_versions(root, pins)


def _input_versions(root, pins):
    if len(pins) > 4096:
        raise paths.ReadBoundary("剪辑或混音来源超过工作台观察上限")
    observed = []
    for rel in sorted(pins):
        try:
            observed.extend(paths.check_evidence(root, [(rel, False)]))
        except _ERRORS:
            observed.append((rel, None))
    if sum(version[4] for _, version in observed if version) > 3 << 30:
        raise paths.ReadBoundary("剪辑或混音证据超过工作台文件大小上限")
    return observed


def editorial_mix_observation(root, revision):
    """Observe pins in bounded canonical receipts; this does not approve a mix."""
    base = "output/production/director/editorial_mixes"
    try:
        paths.checked(root, base, directory=True)
    except FileNotFoundError:
        return []
    plan = saved_plan(root, revision)
    if not plan or plan.get("director_phase") != "video":
        return []
    pid = plan["plan_id"]
    try:
        folder, _ = paths.checked(root, f"{base}/{pid}", directory=True)
    except FileNotFoundError:
        return []
    from ai_studio.core.production import editorial_mix, pipeline
    pins = set()
    for member in paths.children(folder, limit=64):
        if member.suffix != ".json" or not _hash(member.stem):
            continue
        try:
            record, digest = paths.document(root, f"{base}/{pid}/{member.name}", limit=256 << 10)
            if (digest != member.stem or pipeline._sha(pipeline._bytes(record)) != digest
                    or record.get("kind") != editorial_mix.KIND or record.get("plan_id") != pid):
                continue
            spec = record["spec"]
            cues, dialogue, picture = spec["cues"], record["approved_dialogue"], record.get("picture_files", [])
            if any(not isinstance(group, list) for group in (cues, dialogue, picture)):
                continue
            pins.update(paths.relative(pin["path"]) for pin in [spec["mix"], *cues, *dialogue, *picture]
                        if _hash(pin.get("sha256")))
        except _ERRORS:
            # Malformed receipts cannot become verified mixes. The existing
            # production observer notices changes to their files themselves.
            continue
    return _input_versions(root, pins)


def permit_layer_media(root, data, revision, relative, expected_sha):
    """Open only exact, current registered derived candidate media."""
    from ai_studio.core.production import pipeline
    from ai_studio.core.production.director_phase import _approved_review
    from ai_studio.core.production.layer_candidates import for_shot
    editorial = _EDITORIAL_MEDIA.fullmatch(relative)
    match = editorial or _LAYER_MEDIA.fullmatch(relative)
    if not match or not _hash(expected_sha):
        raise paths.ReadBoundary("正式分层视频预览需要明确的候选 SHA-256")
    try:
        plan = saved_plan(root, revision)
        sid = int(match[1])
        if (not plan or plan.get("director_phase") != "video" or data["production"]["kind"] != "comic"
                or _approved_review(root, plan["plan_id"]) != plan):
            raise paths.ReadBoundary("分层视频不属于当前已批准计划")
        _check_video_workflows(root, data["production"], plan)
        row = pipeline._select(plan, sid)
        attempts = pipeline._receipts(root, plan["plan_id"], sid)
        valid = for_shot(root, plan, row, attempts, observe=_observe_pin, only_layer=match[2])
        requested = {"path": relative, "sha256": expected_sha, "kind": "video"}
        if not any((take["layer"].get("kind") == _EDITORIAL_KIND) == bool(editorial)
                   and requested in (take["artifact"], take["layer"].get("preview")) for take in valid):
            raise paths.ReadBoundary("分层视频尚未登记或材料证据已经改变")
    except _ERRORS as exc:
        raise paths.ReadBoundary("正式分层视频证据不可核验") from exc


def _production_history(root, pid, sid, media, pipeline, current_pid):
    folder = pipeline._attempt_dir(root, pid, sid)
    if folder.is_dir():
        paths.children(folder, limit=32)
    receipts = pipeline._receipts(root, pid, sid)
    candidates = []
    for receipt in receipts:
        if receipt["status"] != "rendered":
            continue
        artifact = receipt["artifact"]
        sha = artifact.get("sha256")
        rel = _path_value(media, artifact.get("path"), sha)
        try:
            if rel and paths.file_digest(root, rel) != sha:
                rel = None
        except _ERRORS:
            rel = None
        state = ("needs_human_qc" if current_pid == pid else "stale") if rel else "invalid_or_unavailable"
        candidates.append({
            "type": "production", "id": receipt["render_id"], "stage": artifact.get("kind"),
            "attempt_id": receipt["attempt_id"], "shot_id": sid, "plan_id": pid,
            "status": state, "path": rel, "sha256": sha, "route_id": receipt.get("route_id"),
            "job_id": receipt.get("job_id"),
        })
    return receipts, candidates


def production_view(root, data, shots, media, flow, storyboard, frozen, problems):
    from ai_studio.core.production import durable, pipeline

    blocked = _blocked("production", "authored", "asset_tasks", "quality", "storyboard", "legacy_refs", problems=problems)
    result = {"status": "disabled", "plan_id": None, "approval_status": "unchecked",
              "shots": [], "scope": "durable-receipts"}
    if blocked:
        return {**result, **blocked}, []
    visual = flow.get("visual") or {}
    spec = data.get("production")
    if isinstance(spec, dict) and spec.get("enabled") is True:
        try:
            authored_shots = data.get("shots")
            if (not isinstance(authored_shots, list) or len(authored_shots) != len(shots) or len(shots) > 2048
                    or not all(type(row.get("shot_id")) is int and 0 < row["shot_id"] < 2**63 for row in shots)):
                raise ValueError("正式生产镜头结构无效或超限")
            if flow.get("status") == "blocked":
                result.update(status="blocked", blocked_reasons=flow.get("blocked_reasons", []))
            elif frozen is None:
                result.update(status="needs_review", approval_status="review_required",
                              blocked_reasons=["当前工程版本暂无已保存的生产计划"],
                              shots=[{"shot_id": row["shot_id"], "status": "unchecked"} for row in shots])
                if (spec.get("director") or {}).get("phase") == "video":
                    from ai_studio.core.production import director_phase
                    frames = director_phase.frame_snapshot(root, data, director_phase.settings(data))
                    ids = sorted(frames["chosen"])
                    if ids != sorted(row["shot_id"] for row in shots):
                        raise ValueError("已选首帧与当前镜头不匹配")
                    for card in result["shots"]:
                        card["director_source_bound"] = True
                    flow["visual"] = {"candidate_source":"recorded", "director_stills":{
                        "verified":True, "frames_id":frames["id"], "still_plan_id":frames["plan"]["plan_id"],
                        "selected_count":len(ids), "shot_ids":ids}}
            else:
                from ai_studio.core.production import director_phase
                if frozen.get("director_phase") == "video":
                    _check_video_workflows(root, spec, frozen)
                pid = frozen["plan_id"]
                cards = [_production_card(row) for row in frozen["shots"]]
                if [c["shot_id"] for c in cards] != sorted(s["shot_id"] for s in shots):
                    raise ValueError("计划与当前镜头不匹配")
                evidence = _production_evidence(frozen, media)
                if not evidence["complete"] or any(paths.file_digest(root, item["path"]) != item["sha256"]
                                                   for item in evidence["media"]):
                    raise ValueError("计划输入文件缺失或已改变")
                try:
                    paths.checked(root, f"output/production/reviews/{pid}/approval.json")
                except FileNotFoundError:
                    approval = "awaiting_approval"
                else:
                    if director_phase._approved_review(root, pid) != frozen:
                        raise ValueError("计划批准记录已改变")
                    approval = "approved"
                result.update(status="ready" if approval == "approved" else "needs_review",
                              plan_id=pid, approval_status=approval, blocked_reasons=[], shots=cards, evidence=evidence)
                if flow.get("intent"):
                    visual.update(status=result["status"], plan_id=pid, approval_status=approval,
                                  shots=[dict(c) for c in cards])
                    flow["visual"] = visual
                    flow["status"] = result["status"]
                if frozen.get("director_phase") == "video":
                    frames = director_phase.frame_snapshot(root, data, director_phase.settings(data))
                    selected = {"frames_id": frames["id"], "still_plan_id": frames["plan"]["plan_id"]}
                    if selected != frozen.get("director_storyboard"):
                        raise ValueError("首帧选片与保存的计划不匹配")
                    for row in frozen["shots"]:
                        chosen = frames["chosen"][row["shot_id"]]
                        pin = row["route"]["director_source"]
                        if (pin["attempt_id"] != chosen["attempt_id"] or
                                any(pin[k] != chosen["artifact"][k] for k in ("path", "sha256"))):
                            raise ValueError("首帧来源与保存的计划不匹配")
                    visual["director_stills"] = {**selected, "verified": True, "selected_count": len(cards),
                                                "shot_ids": [c["shot_id"] for c in cards]}
                    visual["candidate_source"] = "recorded"
                elif frozen.get("director_phase") == "stills" and approval == "approved":
                    from ai_studio.core.production.still_adoption import adopted_stills
                    originals = adopted_stills(root, frozen)
                    for card in cards:
                        old = originals.get(card["shot_id"])
                        if old:
                            card.update(adoption=old["adoption"], attempt_id=old["attempt_id"],
                                        candidate=old["artifact"], candidate_status="needs_human_qc")
        except _ERRORS as exc:
            result.update(status="blocked", approval_status="unchecked", blocked_reasons=[str(exc)])
    cards = {row["shot_id"]: row for row in result["shots"]}
    pid = result["plan_id"]
    candidates = []
    frozen_rows = {r["shot_id"]: r for r in frozen["shots"]} if frozen and pid else {}
    unresolved = []
    inspection_budget = 128
    attempt_counts = Counter()
    root_rel = "output/production/attempts"
    try:
        folder, _ = paths.checked(root, root_rel, directory=True)
        plans = [entry for entry in paths.children(folder, limit=128) if _hash(entry.name)]
    except FileNotFoundError:
        plans = []
    except _ERRORS:
        plans = []
        result["history_status"] = "blocked"
    def recent_order(entry):
        try:
            _, info = paths.checked(root, entry.relative_to(root).as_posix(), directory=True)
            return entry.name != pid, -info.st_mtime_ns
        except _ERRORS:
            return entry.name != pid, 0
    plans.sort(key=recent_order)
    for attempt_plan in plans:
        if inspection_budget <= 0:
            result["history_status"] = "truncated"
            break
        try:
            planned_shots = paths.children(attempt_plan, limit=2048)
        except _ERRORS:
            result["history_status"] = "blocked"
            continue
        for entry in planned_shots:
            if not re.fullmatch(r"[1-9][0-9]{0,17}", entry.name):
                continue
            if inspection_budget <= 0:
                result["history_status"] = "truncated"
                break
            inspection_budget -= 1
            sid = int(entry.name)
            shot = cards.get(sid) if attempt_plan.name == pid else None
            try:
                receipts, rows = _production_history(root, attempt_plan.name, sid, media, pipeline, pid if result["approval_status"] == "approved" else None)
                for row in receipts:
                    if row["status"] in {"submitted", "unconfirmed", "interrupted_before_dispatch"} and (
                        attempt_plan.name == pid or
                        row["status"] != "interrupted_before_dispatch" and
                        cards.get(sid, {}).get("route_id") == row.get("route_id")
                    ):
                        unresolved.append({**{key: row[key] for key in ("attempt_id", "status", "plan_id", "shot_id")
                                              if key in row},
                                           "current_plan": attempt_plan.name == pid,
                                           "job_id": row.get("job_id"), "route_id": row.get("route_id")})
                if shot is not None:
                    for row in rows:
                        if (shot.get("route_id") and row.get("route_id") != shot["route_id"]
                                or shot.get("media_type") and row["stage"] != shot["media_type"]):
                            row.update(status="invalid_or_unavailable", path=None)
                    for row in receipts:
                        attempt_counts[row["status"]] += 1
                    shot["attempt_count"] = len(receipts)
                    latest = rows[-1] if rows else None
                    if (result["approval_status"] == "approved" and spec.get("kind") == "comic"
                            and frozen.get("director_phase") == "video"):
                        from ai_studio.core.production.layer_candidates import current_layer, for_shot
                        invalid = []
                        derived = for_shot(root, frozen, frozen_rows[sid], receipts,
                                           invalid=invalid, observe=_observe_pin)
                        if invalid:
                            shot["invalid_layers"] = invalid
                        try:
                            preferred = current_layer(receipts, derived, invalid)
                        except _ERRORS:
                            preferred = latest = None
                            shot["layer_status"] = "invalid_or_unchecked"
                        for take in derived:
                            layer, artifact = take["layer"], take["artifact"]
                            projected = {"type": "production", "id": take["attempt_id"], "stage": "video",
                                         "attempt_id": take["attempt_id"], "shot_id": sid, "plan_id": pid,
                                         "status": "needs_human_qc", "path": artifact["path"],
                                         "sha256": artifact["sha256"], "route_id": take["route_id"],
                                         "layer": _derived_view(layer)}
                            if layer.get("kind") == _EDITORIAL_KIND:
                                projected["candidate_kind"] = _EDITORIAL_KIND
                            rows.append(projected)
                            if take is preferred:
                                latest = projected
                    if latest and "layer" in latest:
                        shot["layer"] = latest["layer"]
                        if latest.get("candidate_kind") == _EDITORIAL_KIND:
                            shot["candidate_kind"] = _EDITORIAL_KIND
                    if latest and latest["path"]:
                        shot.pop("adoption", None)
                        shot.update(attempt_id=latest["attempt_id"], candidate={
                            "kind": latest["stage"], "path": latest["path"], "sha256": latest["sha256"]})
                    shot["candidate_status"] = latest["status"] if latest else (
                        receipts[-1]["status"] if receipts else "not_generated"
                    )
                    if shot.get("layer_status") == "invalid_or_unchecked":
                        shot.update(candidate_status="invalid_or_unchecked",
                                    candidate_reason="当前分层候选或来源证据已失效，请明确选择有效版本")
                    shot["recoverable"] = False
                    if receipts:
                        last = receipts[-1]
                        shot["latest_attempt"] = {key: last[key] for key in ("attempt_id", "status", "plan_id")}
                        quality = data.get("quality") or {}
                        needs_storyboard = (shot.get("media_type") == "video" and isinstance(quality, dict)
                                            and quality.get("enabled") and quality.get("storyboard_review")
                                            and not shot.get("director_source_bound"))
                        if (last["status"] == "submitted" and last.get("route_id") == shot.get("route_id")
                                and result["approval_status"] == "approved"
                                and (not needs_storyboard or storyboard.get("status") == "approved")):
                            base = (entry / last["attempt_id"]).relative_to(root).as_posix()
                            started, _ = paths.document(root, base + "/started.json")
                            _, submitted = durable.read_dispatch(root, base, started)
                            if shot.get("render_mode") == "pika-dialogue-take":
                                from ai_studio.core.production.director_take import OUTPUT as output
                            else:
                                output = spec["workflows"][shot["workflow_id"]]["output"]
                            shot["recoverable"] = bool(submitted and
                                (submitted["output_node"], submitted["media_type"], submitted["output_key"]) ==
                                (output["node"], output["media_type"], output["key"]))
                candidates.extend(rows)
            except _ERRORS as exc:
                if shot is not None:
                    shot.update(candidate_status="invalid_or_unchecked", candidate_reason=str(exc))
                result["history_status"] = "partially_unchecked"
    recorded = visual.get("candidate_source") == "recorded" and result["approval_status"] == "approved"
    if recorded:
        try:
            _recorded_video_adoptions(root, frozen, cards, pipeline)
        except _ERRORS:
            result.update(status="blocked", blocked_reasons=["视频沿用清单缺失或与当前计划不匹配"])
    for shot in result["shots"]:
        # Keep the source identity even when displayed under a newer plan.
        adoption=shot.get('adoption')
        if adoption and result['approval_status']=='approved':
            old=next((c for c in candidates if c['shot_id']==shot['shot_id']
                      and c['attempt_id']==shot.get('attempt_id')
                      and c['plan_id']==adoption['source_plan_id']),None)
            if (old and old.get('route_id')==shot.get('route_id') and old.get('path')==shot['candidate'].get('path')
                    and old.get('path') and old.get('sha256')==shot['candidate'].get('sha256')):
                old.update(plan_id=pid,status='needs_human_qc',adoption=adoption)
                if recorded:
                    pin = frozen["video_carry_forward"][str(shot["shot_id"])]
                    review = pin["review"]
                    old["qc_record_sha256"] = review.get("record_sha256")
                    if old["qc_record_sha256"] is None and review.get("basis") == "new-explicit-review":
                        old["qc_approval_notes"] = review["notes"]
            else:
                shot.update(candidate_status='invalid_or_unchecked',
                            candidate_reason='已采用的原候选缺少可核验预览证据')
        if "candidate_status" not in shot:
            shot["candidate_status"] = ("not_generated" if not result.get("history_status")
                                        else "unchecked")
    if recorded:
        visual.update(status=result["status"], blocked_reasons=result["blocked_reasons"],
                      shots_inspected=len(cards), shots_deferred=0,
                      candidate_count=sum(row["candidate_status"] == "needs_human_qc" for row in cards.values()))
        for row in visual["shots"]:
            card = cards[row["shot_id"]]
            row.update({key: card[key] for key in ("attempt_id", "candidate", "adoption", "layer", "attempt_count",
                        "candidate_status", "candidate_reason", "candidate_kind") if key in card})
        flow["status"] = result["status"]
    result["unresolved_attempts"] = unresolved
    for item in unresolved:
        shot = cards.get(item.get("shot_id")) or {}
        item["recoverable"] = bool(item["current_plan"] and shot.get("recoverable")
                                   and (shot.get("latest_attempt") or {}).get("attempt_id") == item["attempt_id"])
    result["candidate_count"] = len(candidates)
    result["attempt_counts"] = dict(attempt_counts)
    return result, candidates
