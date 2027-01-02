"""Legacy visual selection cards verified without issuing jobs or writing review state."""

from pathlib import Path
import re

from . import paths
from .states import _ERRORS, _blocked, _path_value

_QUALITY_ID = re.compile(r"[A-Za-z0-9-]{1,128}\Z")


def _quality_evidence(store, data, shot, row, stage):
    """Use the same effective recipe and seed verification as an explicit selection."""
    from ai_studio.web.reads.evidence.quality import _check_seed, _selected, _verify_still

    if stage == "video":
        from ai_studio.web.reads.evidence.video import verify_video
        _check_seed(store, row, verify_video(store, data, shot, row, _verify_still, _selected))
    else:
        _verify_still(store, data, shot, row)


def quality_view(root, data, shots, media, problems):
    from ai_studio.core.review.quality import CandidateStore, enabled, STAGES
    from ai_studio.web.reads.evidence.shots import _anchor_bootstrap
    from ai_studio.web.reads.evidence.quality import require_legacy_quality

    blocked = _blocked("quality", "authored", "storyboard", "legacy_refs", problems=problems)
    if blocked:
        return {**blocked, "stages": []}, []
    try:
        is_enabled = enabled(data)
        store = CandidateStore(root)
    except _ERRORS as exc:
        return {"status": "blocked", "stages": [], "blocked_reasons": [str(exc)]}, []
    writable = False
    anchor_sid = None
    if is_enabled:
        try:
            require_legacy_quality(data)
            if len(data.get("shots") or []) > 2048:
                raise ValueError("镜头总数超过工作台候选上限")
            anchor_sid = _anchor_bootstrap(data)
            writable = True
        except _ERRORS:
            pass
    shot_map = {row["shot_id"]: row for row in shots if type(row.get("shot_id")) is int and 0 < row["shot_id"] < 2**63}
    candidates = []
    stages = []
    verification_budget = 256
    for stage in STAGES:
        ids = [0] if stage == "anchor" else sorted(shot_map)
        for sid in ids:
            store_dir = store.stage_dir(stage, sid)
            overview = {"stage": stage, "shot_id": sid, "status": "not_generated", "context": None,
                        "request_attempt": 0, "candidate_count": 0, "selected_id": None}
            try:
                if not store_dir.exists():
                    stages.append(overview)
                    continue
                req, current = store.request(stage, sid), store.current(stage, sid) or {}
                ctx = current.get("context")
                if ctx is not None and not isinstance(ctx, str):
                    raise ValueError("候选上下文不正确")
                overview.update(request=req, request_attempt=req["attempt"], context=ctx)
                entries = paths.children(store_dir, limit=300)
                start_at = len(candidates)
                rows = {row["id"]: row for row in store.candidates(stage, sid)}
                chosen = store.selected(stage, sid)
                if chosen:
                    entries.sort(key=lambda entry: entry.name != chosen["id"])
                wanted = None
                if (store_dir / "selected.json").exists():
                    chosen_record, _ = paths.document(root, (store_dir / "selected.json").relative_to(root).as_posix())
                    wanted = chosen_record.get("id")
                for entry in entries:
                    if not _QUALITY_ID.fullmatch(entry.name) or not (entry / "candidate.json").is_file():
                        continue
                    row = rows.get(entry.name)
                    if not row:
                        candidates.append({"type": "quality", "id": entry.name, "selectable": False,
                                           "stage": stage, "shot_id": sid, "path": None,
                                           "request_attempt": req["attempt"], "status": "invalid_or_unavailable"})
                        continue
                    rel = _path_value(media, row["path"].relative_to(root).as_posix(), row["sha256"])
                    state, basis, detail = "stale", "invalidated", None
                    selectable = False
                    if rel and ctx and row.get("context") == ctx and not ctx.startswith("invalidated-") and is_enabled:
                        active_selection = bool(chosen and chosen["id"] == row["id"])
                        historical = row.get("attempt") != req["attempt"]
                        shot = shot_map.get(anchor_sid if stage == "anchor" else sid)
                        if stage == "video" and "editorial" in problems:
                            state, basis, detail = "blocked", "unsafe_inputs", problems["editorial"]
                        elif not row.get("params"):
                            # The legacy CLI accepts imported rows; show the recorded
                            # choice but don't offer approvals without generated evidence.
                            state = "selected" if active_selection else "blocked"
                            basis, detail = "ledger_only", "缺少可重建的原渲染证据"
                        elif not shot:
                            state, basis, detail = "blocked", "missing_source", "找不到当前有效源镜头"
                        elif verification_budget <= 0:
                            state, basis, detail = "unchecked", "bounded", "候选复验超出本次工作台上限"
                        else:
                            verification_budget -= 1
                            try:
                                _quality_evidence(store, data, shot, row, stage)
                                basis = "effective_inputs_verified"
                                state = "selected" if active_selection else ("history" if historical else "needs_review")
                                selectable = writable and not active_selection
                            except _ERRORS as exc:
                                state, basis, detail = "stale" if active_selection else "blocked", "invalid_evidence", str(exc)
                        if state == "selected":
                            overview["selected_id"] = row["id"]
                    cart = {
                        "type": "quality", "id": row["id"], "stage": stage, "shot_id": sid,
                        "path": rel, "context": row.get("context"), "candidate_attempt": row.get("attempt"),
                        "request_attempt": req["attempt"], "sha256": row.get("sha256"), "seed": row.get("seed"),
                        "status": state if rel else "invalid_or_unavailable",
                        "selectable": selectable, "evidence_status": basis,
                    }
                    if detail:
                        cart["reason"] = detail
                    candidates.append(cart)
                overview["candidate_count"] = len(candidates) - start_at
                if overview["selected_id"]:
                    overview["status"] = "selected"
                elif wanted:
                    overview["status"] = "stale"
                elif overview["candidate_count"]:
                    current_states = {row["status"] for row in candidates[start_at:]}
                    overview["status"] = next(
                        (status for status in ("needs_review", "history", "blocked", "stale", "unchecked") if status in current_states),
                        "invalid_or_unavailable",
                    )
                elif ctx and ctx.startswith("invalidated-"):
                    overview["status"] = "stale"
            except _ERRORS as exc:
                overview.update(status="blocked", blocked_reasons=[str(exc)])
            stages.append(overview)
    overview = {"status": "enabled" if is_enabled else "disabled", "enabled": is_enabled,
                "editable": writable, "stages": stages}
    reference = _reference_view(root, data, shots, store, media, writable)
    if reference is not None:
        overview["reference"] = reference
        overview["anchor_reference"] = reference
    return overview, candidates


def _reference_view(root, data, shots, store, media, writable):
    """An explicitly authored reference, or the existing legacy default if safe."""
    import hashlib
    from ai_studio.core.asset_tasks.ledger.storage import image_metadata
    from ai_studio.core.review.quality import IMAGE_EXTS, _uses_global_reference

    try:
        configured = data.get("character_ref_image")
        if not configured and not any(_uses_global_reference(data, shot) for shot in shots):
            return None
        rel = paths.relative(configured, authored=True) if configured else "character_ref.png"
        extension = Path(rel).suffix.casefold()
        if rel not in media or extension not in IMAGE_EXTS:
            return None
        with paths.stream(root, rel, limit=64 << 20) as (handle, _):
            raw = handle.read((64 << 20) + 1)
        image_metadata(raw, extension)
        sha = hashlib.sha256(raw).hexdigest()
        approved = False
        try:
            pin, _ = paths.document(root, "output/review/quality/anchor/approved-reference.json", limit=64 << 10)
            approved = pin.get("path") == str((root / rel).resolve(strict=True)) and pin.get("sha256") == sha
        except FileNotFoundError:
            pass
        derived = False
        if not configured:
            derived = (store.current("anchor", 0) is not None
                       or (store.stage_dir("anchor", 0) / "request.json").exists())
        needs_approval = writable and not approved and not derived
        if approved or needs_approval:
            return {
                "path": rel, "sha256": sha, "kind": "image", "approved": approved, "needs_approval": needs_approval,
                "status": "approved" if approved else "awaiting_approval",
            }
    except _ERRORS:
        pass
    return None
