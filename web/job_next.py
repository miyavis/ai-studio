"""Human/Agent advisory actions derived from the workbench's existing evidence."""
from __future__ import annotations

from collections import defaultdict

from .read_model import _scrub


def _action(stage, kind, module=None, *args, **fields):
    if module is not None:
        fields["argv"] = ["python", "-m", module, ".", *map(str, args)]
    return {"stage": stage, "action": kind, **fields}


def _production_pending(production):
    plan_id = production.get("plan_id")
    verified = production.get("approval_status") == "approved"
    pending = {}
    by_shot = defaultdict(list)
    for row in production.get("unresolved_attempts") or []:
        by_shot[row["shot_id"]].append(row)
    for shot in production.get("shots", []):
        sid = shot["shot_id"]
        latest = shot.get("latest_attempt") or {}
        unresolved = by_shot[sid]
        if not unresolved and latest.get("status") in {"submitted", "unconfirmed", "pending", "interrupted_before_dispatch"}:
            unresolved = [latest]
        if not unresolved:
            if shot.get("candidate_status") in {"submitted", "unconfirmed", "pending", "pending_or_interrupted"}:
                pending[sid] = _action("visual", "inspect_submission", shot_id=sid)
            continue
        row = next((r for r in unresolved if r.get("recoverable") is True), unresolved[0])
        aid, original_plan = row.get("attempt_id"), row.get("plan_id", plan_id)
        if (verified and row.get("recoverable") is True and row["status"] == "submitted"
                and aid and original_plan == plan_id):
            pending[sid] = _action("visual", "recover_attempt", "cli.production", "recover", sid, aid,
                                   plan_id, shot_id=sid, plan_id=plan_id, attempt_id=aid,
                                   note="只从已有作业恢复；不会提交新任务。")
        else:
            pending[sid] = _action("visual", "inspect_submission", shot_id=sid,
                                   attempt_id=aid, plan_id=original_plan,
                                   note="请检查原始作业或手动核对历史；不要重投。")
    return pending


def _legacy_quality_next(snapshot):
    quality = snapshot.get("quality") or {}
    if quality.get("status") == "blocked":
        return [_action("quality", "inspect_quality")]
    if quality.get("enabled") is not True and quality.get("status") not in {"ready", "enabled"}:
        return []
    reference = quality.get("reference") or {}
    if reference.get("needs_approval") is True and reference.get("path") and reference.get("sha256"):
        return [_action("quality", "review_reference", "cli.review_shots", "approve-reference",
                        path=reference["path"], sha256=reference["sha256"],
                        note="先人工核对现有定妆图。此状态命令不会替你批准。")]
    stages = quality.get("stages", [])
    for stage in ("anchor", "preview", "image", "tail", "video"):
        targets = [row for row in stages if row.get("stage") == stage
                   and row.get("status") in {"needs_review", "context_recorded", "stale"}]
        if targets:
            return [_action("quality", "review_candidates", "cli.review_shots", "gallery", "--stage", stage,
                            shot_id=row["shot_id"], quality_stage=stage,
                            note="先查看当前候选及原审批，再明确选择。") for row in targets[:30]]
    storyboard = snapshot.get("storyboard") or {}
    if storyboard.get("status") == "awaiting_approval" and storyboard.get("review_id"):
        return [_action("storyboard", "review_storyboard", review_id=storyboard["review_id"],
                        note="请人工打开当前正式分镜核对；状态命令不会批准。")]
    missing = [row["shot_id"] for row in stages if row.get("stage") in {"preview", "image"}
               and row.get("status") == "not_generated"]
    if missing:
        return [_action("quality", "inspect_missing_images", shot_ids=sorted(set(missing))[:30],
                        note="核对定妆参考、正式/素材闸门后，才明确请求适用的首帧操作。")]
    return [_action("quality", "inspect_quality", "cli.review_shots", "status")]


def _formal_without_flow(snapshot, production, pending_shots):
    pid = production.get("plan_id")
    approval = production.get("approval_status")
    if production.get("status") == "blocked":
        return [_action("visual", "inspect_plan", "cli.production", "plan")]
    if not pid:
        return []
    if approval == "review_required":
        return [_action("visual", "review_plan", "cli.production", "review", pid, plan_id=pid,
                        note="先冻结并打开当前正式计划审核页。")]
    if approval == "awaiting_approval":
        return [_action("visual", "explicit_approve", "cli.production", "approve", pid, plan_id=pid,
                        note="仅在人工核对当前冻结审核页并明确授权后执行。")]
    if approval != "approved":
        return []
    candidates = {}
    for row in snapshot.get("candidates", []):
        if (row.get("type") == "production" and row.get("plan_id") == pid
                and row.get("status") == "needs_human_qc" and row.get("attempt_id")):
            candidates[row["shot_id"]] = row["attempt_id"]
    quality = (snapshot.get("project") or {}).get("quality") or {}
    if not isinstance(quality, dict):
        quality = {}
    suggestions = []
    for shot in production.get("shots", [])[:100]:
        sid = shot["shot_id"]
        if sid in pending_shots:
            continue
        latest = shot.get("latest_attempt") or {}
        candidate_status = shot.get("candidate_status")
        if (latest.get("status") in {"failed", "blocked", "abandoned"} or
                candidate_status in {"invalid_or_unavailable", "invalid_or_unchecked", "unchecked", "stale"}):
            suggestions.append(_action("visual", "inspect_candidate_history", "cli.production", "report",
                                       "--shot", sid, shot_id=sid, plan_id=pid, attempt_id=latest.get("attempt_id")))
        elif sid in candidates:
            suggestions.append(_action("visual", "qc_candidate", "cli.production", "qc", "--shot", sid,
                                       "--attempt", candidates[sid], shot_id=sid, plan_id=pid,
                                       attempt_id=candidates[sid], note="仍需人工检查画面。"))
        elif (shot.get("status") == "ready" and candidate_status == "not_generated" and not latest):
            if (shot.get("media_type") == "video" and quality.get("enabled") is True
                    and quality.get("storyboard_review") is True
                    and (snapshot.get("storyboard") or {}).get("status") != "approved"):
                suggestions.append(_action("storyboard", "review_storyboard", shot_id=sid))
            else:
                suggestions.append(_action("visual", "render_approved_shot", "cli.production", "render", sid,
                                           pid, shot_id=sid, plan_id=pid,
                                           note="明确请求后才渲染；状态命令不会提交。"))
    return suggestions


def next_actions(snapshot, root):
    flow = snapshot.get("flow") or {}
    production = snapshot.get("production") or {}
    pending_shots = _production_pending(production)
    owned = flow.get("next_actions") or []
    if owned:
        # Older flow summaries may suggest render even with outstanding
        # receipts. Replace such actions with exact recovery/manual inspection.
        result = list(pending_shots.values())
        result.extend(row for row in owned if row.get("shot_id") not in pending_shots
                      or row["stage"] != "visual")
        return result[:100]
    result = list(pending_shots.values())
    if flow.get("status") == "blocked":
        result.append(_action("editorial", "inspect_flow", "cli.asset_tasks", "flow"))
    result.extend(_formal_without_flow(snapshot, production, pending_shots))
    assets = snapshot.get("asset_tasks") or {}
    if assets.get("status") == "blocked":
        result.append(_action("assets", "inspect_asset_dag", "cli.asset_tasks", "status"))
    elif assets.get("status") == "ready":
        from core.asset_tasks.flows.status import _asset_next
        for task in assets.get("tasks", [])[:100]:
            try:
                row = _asset_next(root, snapshot["project"], task, assets["max_attempts"])
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                row = _action("assets", "inspect_ledger", task_id=task.get("task_id"))
            if row:
                result.append(_scrub(row, root))
    result.extend(_legacy_quality_next(snapshot))
    return result[:100]
