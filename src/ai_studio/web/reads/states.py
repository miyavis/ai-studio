"""Project existing asset reviews and storyboard documents into safe workbench cards."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
import re

from . import paths

_ERRORS = (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, OverflowError)
_HASH = re.compile(r"[0-9a-f]{64}\Z")


def _blocked(*keys, problems):
    reasons = [problems[key] for key in keys if key in problems]
    return {"status": "blocked", "blocked_reasons": reasons} if reasons else None


def _hash(value):
    return isinstance(value, str) and bool(_HASH.fullmatch(value))


def _path_value(media, rel, sha):
    if isinstance(rel, str) and rel in media and _hash(sha):
        return rel
    return None


def asset_view(root, data, media, problems, *, _flow_report=None):
    from ai_studio.core.asset_tasks.dag import _digest, _identity
    from ai_studio.core.asset_tasks.ledger.approval import _snapshot
    from ai_studio.core.asset_tasks.flows.status import _frozen_review
    from ai_studio.core.asset_tasks.gate import asset_status

    blocked = _blocked("asset_tasks", "authored", problems=problems)
    if blocked:
        return {**blocked, "tasks": []}, []
    try:
        # _flow_report is a fresh report observed internally by model.py in
        # this same request, with project/evidence revisions guarded there.
        # Standalone callers always perform their own verification.
        status = _flow_report if _flow_report is not None else asset_status(data, root, include_ledger=True)
    except _ERRORS as exc:
        return {"status": "blocked", "tasks": [], "blocked_reasons": [str(exc)]}, []
    candidates = []
    authored = defaultdict(list)
    if status.get("status") == "ready":
        for requirement in data["production"]["asset_tasks"].get("requirements", []):
            authored[_digest(_identity(requirement))].append(requirement.get("prompt", ""))
    for task in status.get("tasks", []):
        if len(authored[task["task_id"]]) == 1:
            task["editable_prompt"] = authored[task["task_id"]][0]
        history = task.get("history", {})
        decisions = {row["attempt_id"]: row for row in history.get("approvals", [])}
        for attempt in history.get("attempts", []):
            if attempt["status"] != "candidate":
                continue
            aid = attempt["attempt_id"]
            pin = attempt["candidate"]
            approval = decisions.get(aid)
            frozen = None
            parent_state = "stale" if attempt["dependency_pins"] != task["dependency_pins"] else "needs_review"
            if approval:
                parent_state = "promoted" if approval["promoted"] else "approved"
            rel = _path_value(media, pin.get("path"), pin.get("sha256"))
            try:
                if rel and paths.file_digest(root, rel) != pin["sha256"]:
                    rel = None
            except _ERRORS:
                rel = None
            row = {"type": "asset", "id": aid, "task_id": task["task_id"], "attempt_id": aid,
                   "status": parent_state if rel else "invalid_or_unavailable", "path": rel,
                   "sha256": pin.get("sha256"), "asset_id": task["asset_id"],
                   "fingerprint": task["fingerprint"], "stage": "asset"}
            if rel and not approval and parent_state == "needs_review":
                try:
                    frozen = _frozen_review(root, task, attempt)
                except _ERRORS:
                    row["status"] = "invalid_review_evidence"
            if rel and (approval or frozen):
                review = approval or frozen
                if _hash(review.get("approval_id")):
                    row["approval_id"] = review["approval_id"]
                if frozen and frozen.get("review_path"):
                    row["review_path"] = frozen["review_path"]
                pins = [("素材候选", pin), *(("已批准上游参考", ref) for ref in attempt["dependency_pins"].values())]
                review_media = [{"kind": "image", "name": name, "path": entry["path"], "sha256": entry["sha256"]}
                                for name, entry in pins if _path_value(media, entry.get("path"), entry.get("sha256"))]
                row["evidence"] = {"complete": len(review_media) == len(pins), "media": review_media,
                                   "facts": _snapshot(attempt)}
            candidates.append(row)
    status["counts"] = dict(Counter(task["status"] for task in status.get("tasks", [])))
    return status, candidates


def _timeline(root, rel, media):
    data, _ = paths.document(root, rel)
    shots = data.get("shots")
    if not isinstance(shots, list) or not all(isinstance(row, dict) for row in shots):
        raise ValueError("分镜文件缺少有效镜头列表")
    if len(shots) > 2048:
        raise ValueError("分镜镜头数超过工作台上限")
    prefix = rel.rsplit("/", 1)[0]
    def resolve(value, folder_relative):
        if not isinstance(value, str):
            return None
        try:
            value = paths.relative(value, authored=True)
        except paths.ReadBoundary:
            return None
        if folder_relative and value.startswith("assets/") and prefix + "/" + value in media:
            return prefix + "/" + value
        return value if value in media else None
    for row in shots:
        if "image" in row:
            row["image"] = resolve(row["image"], True)
        if "source_image" in row:
            row["source_image"] = resolve(row["source_image"], False)
        if isinstance(row.get("references"), list):
            row["references"] = [path for item in row["references"] if (path := resolve(item, False))]
    if "audio" in data:
        data["audio"] = resolve(data["audio"], True)
    return data


def _freeze_status(root, data, overview):
    """Use the explicit write action's read-only input gate; never publish a review."""
    from ai_studio.web.actions.storyboard import prepare_workbench_storyboard

    try:
        snapshot = prepare_workbench_storyboard(root, data)
        # Immutable review IDs cannot be replaced. A damaged pre-existing
        # directory must be diagnosed, not advertised as ready to freeze.
        if snapshot.folder.exists():
            snapshot.verify()
        return {**overview, "can_review": True, "blocked_reasons": []}
    except _ERRORS as exc:
        return {**overview, "can_review": False, "blocked_reasons": [str(exc)]}


def storyboard_view(root, data, media, problems):
    from ai_studio.core.review.quality import enabled, storyboard_durations
    from ai_studio.core.review.storyboard import prepare_formal_storyboard

    blocked = _blocked("storyboard", "quality", "authored", "legacy_refs", problems=problems)
    if blocked:
        return {**blocked, "formal_status": "blocked", "timeline": None, "can_review": False}
    preview_rel = "output/storyboard/timeline.json"
    approved_rel = "output/review/quality/storyboard.json"
    pending_rel = "output/review/quality/storyboard-preview.json"
    overview = {"status": "not_generated", "timeline": None, "can_review": False}
    try:
        if (root / preview_rel).exists():
            overview.update(status="available", source=preview_rel, timeline=_timeline(root, preview_rel, media))
        if not (enabled(data) and data["quality"].get("storyboard_review") is True):
            return overview
        if not (root / pending_rel).exists():
            return _freeze_status(root, data, {**overview, "formal_status": "not_generated"})
        pending, _ = paths.document(root, pending_rel)
        review_id = pending.get("review_id")
        if not _hash(review_id):
            raise ValueError("无效正式分镜版本记录")
        result = prepare_formal_storyboard(data, root, storyboard_durations(root))
        if pending != result.record:
            return _freeze_status(root, data, {**overview, "status": "stale", "formal_status": "stale"})
        result.verify()
        approved, _ = paths.document(root, approved_rel) if (root / approved_rel).exists() else (None, None)
        status = "approved" if approved == pending else "awaiting_approval"
        rel = f"output/review/storyboards/{review_id}/timeline.json"
        timeline = _timeline(root, rel, media)
        prefix = rel.rsplit("/", 1)[0]
        evidence = {"media": [
            {"path": f"{prefix}/{name}", "sha256": result.checksums[name],
             "kind": "image", "name": Path(name).name}
            for name in sorted(result.sources) if f"{prefix}/{name}" in media
        ], "facts": result.record}
        evidence["complete"] = len(evidence["media"]) == len(result.sources)
        return {"status": status, "formal_status": status, "review_id": review_id, "can_review": False,
                "source": rel, "timeline": timeline, "evidence": evidence}
    except _ERRORS as exc:
        state = "stale" if (root / pending_rel).exists() else "blocked"
        return {**overview, "status": state, "formal_status": state, "can_review": False,
                "blocked_reasons": [str(exc)]}
