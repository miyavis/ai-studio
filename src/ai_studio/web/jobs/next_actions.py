"""Human/Agent advisory actions derived from the workbench's existing evidence."""
from __future__ import annotations

from collections import defaultdict

from ai_studio.web.reads.model import _scrub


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
            pending[sid] = _action("visual", "recover_attempt", "ai_studio.cli.production", "recover", sid, aid,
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
        return [_action("quality", "review_reference", "ai_studio.cli.review_shots", "approve-reference",
                        path=reference["path"], sha256=reference["sha256"],
                        note="先人工核对现有定妆图。此状态命令不会替你批准。")]
    stages = quality.get("stages", [])
    for stage in ("anchor", "preview", "image", "tail", "video"):
        targets = [row for row in stages if row.get("stage") == stage
                   and row.get("status") in {"needs_review", "context_recorded", "stale"}]
        if targets:
            return [_action("quality", "review_candidates", "ai_studio.cli.review_shots", "gallery", "--stage", stage,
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
                        note="旧入口只保留审核；请先初始化导演台，再走正式计划与预检。")]
    return [_action("quality", "inspect_quality", "ai_studio.cli.review_shots", "status")]


def _formal_without_flow(snapshot, production, pending_shots):
    pid = production.get("plan_id")
    approval = production.get("approval_status")
    if production.get("status") == "blocked":
        return [_action("visual", "inspect_plan", "ai_studio.cli.production", "plan")]
    if not pid:
        return [_action("visual", "inspect_plan", "ai_studio.cli.production", "plan")] if approval == "review_required" else []
    if approval == "review_required":
        return [_action("visual", "review_plan", "ai_studio.cli.production", "review", pid, plan_id=pid,
                        note="先冻结并打开当前正式计划审核页。")]
    if approval == "awaiting_approval":
        return [_action("visual", "explicit_approve", "ai_studio.cli.production", "approve", pid, plan_id=pid,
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
            suggestions.append(_action("visual", "inspect_candidate_history", "ai_studio.cli.production", "report",
                                       "--shot", sid, shot_id=sid, plan_id=pid, attempt_id=latest.get("attempt_id")))
        elif sid in candidates:
            if shot.get("media_type") == "video" and (snapshot.get("shot_progress") or {}).get("stage") == "video":
                # Recorded per-take results are displayed directly by the viewer.
                continue
            suggestions.append(_action("visual", "qc_candidate", "ai_studio.cli.production", "qc", "--shot", sid,
                                       "--attempt", candidates[sid], shot_id=sid, plan_id=pid,
                                       attempt_id=candidates[sid], note="仍需人工检查画面。"))
        elif (shot.get("status") == "ready" and candidate_status == "not_generated" and not latest):
            if (shot.get("media_type") == "video" and not shot.get("director_source_bound") and quality.get("enabled") is True
                    and quality.get("storyboard_review") is True
                    and (snapshot.get("storyboard") or {}).get("status") != "approved"):
                suggestions.append(_action("storyboard", "review_storyboard", shot_id=sid))
            else:
                suggestions.append(_action("visual", "render_approved_shot", "ai_studio.cli.production", "render", sid,
                                           pid, shot_id=sid, plan_id=pid,
                                           note="明确请求后才渲染；状态命令不会提交。"))
    return suggestions


def _music_steps(snapshot, phase):
    music = snapshot.get("music") or {}
    timeline = snapshot.get("music_timeline") or {}
    if not phase or snapshot.get("kind") != "mv" or timeline.get("status") == "disabled":
        return []
    if not music.get("selected"):
        review = [row for row in music.get("candidates", [])
                  if row.get("state") == "ready" and row.get("mode") != "sfx" and row.get("sha256") and row.get("stale") is not True]
        pending = [row for row in music.get("candidates", []) if row.get("state") in {"submitted", "unconfirmed"}]
        if review:
            return [_action("music", "review_music_candidate", candidate_id=row["candidate_id"],
                            note="试听这个确切版本；不能通过 Agent 状态命令替代人工批准。")
                    for row in review[:10]]
        if pending:
            return [_action("music", "recover_music_candidate", "ai_studio.cli.music", "recover", row["candidate_id"],
                            candidate_id=row["candidate_id"], note="只核对原作业，不再提交。") for row in pending[:10]]
        return [_action("music", "prepare_music", "ai_studio.cli.music", "status",
                        note="先准备原创候选或导入授权音频，显式定稿后再锁定分镜。")]
    state = timeline.get("status")
    draft = (snapshot.get("music_analysis") or {}).get("analyses") or []
    if state != "approved" and any(
        any(rows and key not in set(item.get("preserved_fields", []))
            for key, rows in (item.get("proposed") or {}).items()) for item in draft
    ):
        return [_action("editorial", "review_analysis_draft", "ai_studio.cli.music_analysis", "status",
                        note="核对真实分析建议，仅显式应用未编排字段，不能自动批准时间轴。")]
    if state == "approved":
        return []
    if state == "needs_approval":
        return [_action("editorial", "review_music_timeline", "ai_studio.cli.mv_timeline", "plan",
                        timeline_id=(timeline.get("timeline") or {}).get("timeline_id"),
                        note="核对聆听、章节、乐句、字幕和镜头时间；明确批准后才继续生产。")]
    return [_action("editorial", "edit_music_timeline", "ai_studio.cli.mv_timeline", "status",
                    note=timeline.get("reason") or "需要有效的歌曲时间轴。")]


def _director_steps(snapshot, phase, production):
    pid = production.get("plan_id")
    if not phase or not pid or production.get("approval_status") != "approved":
        return []
    if production.get("unresolved_attempts"):
        return []
    expected = {row["shot_id"] for row in production.get("shots", [])}
    kind = "image" if phase == "stills" else "video"
    ready = {row.get("shot_id") for row in snapshot.get("candidates", [])
             if row.get("type") == "production" and row.get("status") == "needs_human_qc"
             and row.get("plan_id") == pid and row.get("stage") == kind and row.get("path")}
    if not expected or ready != expected:
        return []
    if phase == "stills":
        return [_action("visual", "director_select_stills", plan_id=pid,
                        note="逐镜选定并核验静帧后，明确切换到视频阶段。")]
    if any(item.get("verified") and item.get("plan_id") == pid
           and (snapshot.get("kind") not in {"comic", "animation"} or item.get("current_soundtrack") is True)
           for item in (snapshot.get("delivery") or {}).get("formal_exports", [])):
        return []
    if (snapshot.get("project") or {}).get("compose", True) is not True:
        return []
    if snapshot.get("kind") in {"comic", "animation"}:
        progress = snapshot.get("shot_progress") or {}
        if (progress.get("proof_status") != "verified" or progress.get("plan_id") != pid
                or progress.get("go_shots") != len(expected)):
            return []
    return [_action("visual", "director_select_final", plan_id=pid,
                    note="逐镜核对视频候选，之后以已批准音轨合成独立交付文件。")]


def _additional_steps(snapshot):
    timeline = (snapshot.get("soundtrack") or {}).get("timeline") or {}
    progress = snapshot.get("shot_progress") or {}
    if (snapshot.get("kind") in {"comic", "animation"} and progress.get("stage") == "video" and
            (progress.get("proof_status") != "verified" or not progress.get("total")
             or progress.get("go_shots") != progress.get("total"))):
        timeline = {}
    steps = []
    if timeline.get("status") == "needs_approval":
        steps.append(_action("sound", "review_soundtrack", "ai_studio.cli.soundtrack", "plan",
                             note="核对批准的 Cue 音源、时段和混音参数，不自动批准。"))
    elif timeline.get("status") == "approved":
        steps.append(_action("sound", "mix_soundtrack", "ai_studio.cli.soundtrack", "status",
                             note="确认当前获批的混音计划，明确请求后才混音。"))
    if (snapshot.get("postprocess") or {}).get("exports"):
        steps.append(_action("delivery", "prepare_derivative", "ai_studio.cli.postprocess", "status",
                             note="成片历史可用于独立分辨率和补帧计划；真实摘要和帧率仍需预检。"))
    return steps


def next_actions(snapshot, root):
    flow = snapshot.get("flow") or {}
    production = snapshot.get("production") or {}
    pending_shots = _production_pending(production)
    authored = (snapshot.get("project") or {}).get("production") or {}
    director = authored.get("director") if isinstance(authored, dict) else None
    phase = director.get("phase") if isinstance(director, dict) else None
    music = _music_steps(snapshot, phase)
    if music:
        return music + list(pending_shots.values())
    editorial = _director_steps(snapshot, phase, production) + _additional_steps(snapshot)
    owned = flow.get("next_actions") or []
    if owned:
        # Older flow summaries may suggest render even with outstanding
        # receipts. Replace such actions with exact recovery/manual inspection.
        result = list(pending_shots.values()) + editorial
        for row in owned:
            if row.get("shot_id") in pending_shots and row["stage"] == "visual":
                continue
            result.append(row)
        return result[:100]
    result = list(pending_shots.values()) + editorial
    if flow.get("status") == "blocked":
        result.append(_action("editorial", "inspect_flow", "ai_studio.cli.asset_tasks", "flow"))
    result.extend(_formal_without_flow(snapshot, production, pending_shots))
    assets = snapshot.get("asset_tasks") or {}
    if assets.get("status") == "blocked":
        result.append(_action("assets", "inspect_asset_dag", "ai_studio.cli.asset_tasks", "status"))
    elif assets.get("status") == "ready":
        from ai_studio.core.asset_tasks.flows.status import _asset_next
        for task in assets.get("tasks", [])[:100]:
            try:
                row = _asset_next(root, snapshot["project"], task, assets["max_attempts"], records_only=True)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                row = _action("assets", "inspect_ledger", task_id=task.get("task_id"))
            if row:
                result.append(_scrub(row, root))
    result.extend(_legacy_quality_next(snapshot))
    if (not phase and snapshot.get("kind") in {"mv", "comic"}
            and production.get("status") == "disabled"):
        kind = snapshot["kind"]
        result.append(_action("visual", "director_initialize", "ai_studio.cli.production", "init", "--kind", kind,
                              note="先预览旧工程迁移；确认后才写入导演台配置。历史候选不删除。"))
    return result[:100]
