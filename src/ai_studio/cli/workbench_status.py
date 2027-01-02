"""Read-only Agent contract for a local project; no server or FastAPI required."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import time

from ai_studio.web.reads.monitoring.next_actions import next_actions
from ai_studio.web.reads.model import project_snapshot, state_revision

_MAX_WAIT = 60
_REVISION = re.compile(r"[0-9a-f]{64}\Z")


def _observed(project):
    snapshot = project_snapshot(project)
    return snapshot, next_actions(snapshot, project.absolute())


def _advisory(actions):
    return {"next_actions": actions, "next_status": "needs_action" if actions else "no_advice"}


def _no_assets_required(snapshot):
    assets = snapshot["asset_tasks"]
    production = snapshot["project"].get("production") or {}
    config = production.get("asset_tasks") if isinstance(production, dict) else None
    return (snapshot["kind"] == "mv" and isinstance(config, dict) and production.get("enabled") is True
            and config.get("enabled") is True and assets.get("enabled") is True
            and assets.get("status") == "ready" and assets.get("tasks") == [] and assets.get("all_approved") is True)


def _role_briefs(snapshot, dialogue):
    """Optional read-only work for the director's helpers, never runner actions."""
    kind = snapshot["kind"]
    if kind not in ("mv", "comic"):
        return {}
    mv = kind == "mv"
    progress = snapshot["shot_progress"]
    plan = snapshot["production"]
    stage = progress.get("stage")
    pid = plan.get("plan_id")
    if plan.get("history_status") or progress.get("selection_status") == "multiple_exports":
        return {}
    briefs = {}
    if progress.get("proof_status") != "verified":
        intent = snapshot["flow"].get("intent") or {}
        # A missing song or voice can block rendering while creative work is still possible.
        if (stage == "video" or pid or snapshot["native_jobs"] or
                (progress.get("proof_status") == "blocked" and not intent)):
            return {}
        script = snapshot["project"].get("screenplay")
        if not mv and (not isinstance(script, dict) or script.get("status") not in ("confirmed", "approved")):
            return {}
        assets = snapshot["asset_tasks"]
        if not _no_assets_required(snapshot) and (not assets.get("tasks") or not assets.get("all_approved")):
            briefs["art"] = {"task": "visual_concept" if mv else "cast_and_sets"}
        if mv:
            music = snapshot["music"]
            if music.get("status") == "blocked" or music.get("reason"):
                return briefs
            if not music.get("selected"):
                briefs["sound"] = {"task": "song_brief"}
            elif snapshot["music_timeline"].get("status") != "approved":
                briefs["sound"] = {"task": "music_timing"}
        elif not intent.get("formal_ready") or dialogue["approved_with_windows"] < dialogue["recorded_voice_shots"]:
            briefs["sound"] = {"task": "voice_design"}
        if intent.get("formal_ready") is True and "sound" not in briefs:
            briefs["camera"] = {"task": "phrase_shots" if mv else "dialogue_shots"}
        return briefs

    if (stage not in ("stills", "video") or not pid or pid != progress.get("plan_id")
            or plan.get("approval_status") != "approved" or plan.get("status") == "blocked"):
        return {}
    busy = {row["shot_id"] for row in snapshot["native_jobs"]}
    current = [row for row in progress["shots"] if row.get("current") and row["shot_id"] not in busy]
    # Ambiguous takes need the director's attention. Never pick one by listing order.
    if len({row["shot_id"] for row in current}) != len(current):
        return {}
    review = sorted(row["shot_id"] for row in current if row["qc_status"] in ("unknown", "missing"))
    if review:
        briefs["qa"] = {"task": "review_stills" if stage == "stills" else "review_video", "shot_ids": review}
    repair = sorted(row["shot_id"] for row in current if row["qc_status"] == "fail")
    if repair:
        briefs["art"] = {"task": "identity_notes", "shot_ids": repair}
        briefs["camera"] = {"task": "continuity_notes", "shot_ids": repair}
    if (stage == "video" and not busy and not progress.get("failed_shots")
            and progress.get("total") and progress["go_shots"] == progress["total"]):
        delivery = snapshot["delivery"]
        if delivery.get("status") == "blocked" or delivery.get("exports_truncated"):
            return {}

        def matches(row):
            return (row.get("verified") and row.get("current_plan") and row.get("plan_id") == pid
                    and row.get("current_soundtrack") is True)

        exports = [row for row in delivery["formal_exports"] if matches(row)]
        if len(exports) > 1:
            return {}
        if exports:
            eid = exports[0]["export_id"]
            if any(matches(row) and row.get("export_id") == eid and row.get("visual_qc_go")
                   for row in delivery["independent"]):
                return {}
            briefs["qa"] = {"task": "review_delivery", "export_id": eid}
        else:
            briefs["sound"] = {"task": "lyrics_and_sync" if mv else "score_and_mix"}
            briefs["camera"] = {"task": "cut_notes"}
    return briefs


def _summary(snapshot):
    """Project one existing snapshot without planning, probing or granting approval."""
    def fields(row, *keys):
        return {key: row[key] for key in keys if key in row}

    result = fields(snapshot, "title", "kind", "category", "revision", "state_revision", "warnings", "native_jobs")
    result["timeline_evidence"] = fields(snapshot.get("timeline_evidence", {}), "version", "phase",
                                         "delivery", "video_completion")
    progress = snapshot["shot_progress"]
    # Per-take rows include superseded takes. Only the existing aggregate reflects current QC.
    result["shot_progress"] = {key: value for key, value in progress.items() if key != "shots"}
    result["production"] = fields(snapshot["production"], "status", "plan_id", "approval_status",
                                  "blocked_reasons", "history_status")
    result["asset_tasks"] = fields(snapshot["asset_tasks"], "status", "counts", "all_approved")
    result["asset_tasks"]["not_required"] = _no_assets_required(snapshot)
    result["flow"] = fields(snapshot["flow"], "status", "blocked_reasons")
    intent = snapshot["flow"].get("intent") or {}
    result["flow"].update(fields(intent, "formal_ready"))
    result["music"] = fields(snapshot["music"], "status", "reason")
    if snapshot["kind"] == "mv":
        result["music_timeline"] = fields(snapshot["music_timeline"], "status", "reason")
    else:
        script = snapshot["project"].get("screenplay")
        result["screenplay"] = fields(script, "status") if isinstance(script, dict) else {}
        rows = (intent.get("timeline") or {}).get("shots", [])
        voiced = [row["dialogue"] for row in rows
                  if (row.get("dialogue") or {}).get("mode") in ("dialogue", "voiceover", "singing")]
        result["dialogue"] = {"recorded_voice_shots": len(voiced),
                              "approved_with_windows": sum(1 for line in voiced if line.get("windows")
                                                           and (line.get("audio") or {}).get("approved") is True)}
        result["soundtrack"] = fields(snapshot["soundtrack"].get("timeline") or {}, "status")
    result["role_briefs"] = _role_briefs(snapshot, result.get("dialogue"))
    delivery = snapshot["delivery"]
    result["delivery"] = fields(delivery, "status", "reason", "exports_truncated", "preview_status",
                                "independent_status", "formal_status")
    preview = delivery.get("preview")
    if delivery.get("preview_status") == "verified" and isinstance(preview, dict) and preview.get("verified") is True:
        result["delivery"]["preview"] = {
            **fields(preview, "verified", "frames", "fps", "size"),
            "shot_count": len(preview["shots"]), "cover_count": len(preview["covers"])}
    for key in ("formal_exports", "independent"):
        result["delivery"][key] = [fields(row, "export_id", "plan_id", "current_plan", "current_soundtrack",
                                          "verified", "visual_qc_go")
                                   for row in delivery.get(key, [])]
    return result


def _wait_for_change(project, since, timeout):
    deadline = time.monotonic() + timeout
    since = state_revision(project) if since is None else since
    while True:
        latest = state_revision(project)
        if latest != since:
            snapshot, actions = _observed(project)
            if snapshot["state_revision"] != since:
                return {"status": "changed", "revision": snapshot["revision"],
                        "state_revision": snapshot["state_revision"], **_advisory(actions)}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"status": "timeout", "state_revision": latest}
        time.sleep(min(remaining, 0.5))


def _timeout(raw):
    try:
        n = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("timeout 需要 0–60 秒整数") from exc
    if not 0 <= n <= _MAX_WAIT:
        raise argparse.ArgumentTypeError("timeout 需要 0–60 秒整数")
    return n


def _since(raw):
    if not _REVISION.fullmatch(raw):
        raise argparse.ArgumentTypeError("--since 需要完整的 state_revision")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="读取当前工程、审批及候选快照")
    status.add_argument("--summary", action="store_true", help="仅返回续作摘要，省略媒体清单、提示词和完整候选")
    commands.add_parser("next", help="只报告建议动作；不会执行命令或提交任务")
    wait = commands.add_parser("wait", help="最多等待指定秒数，不批准或恢复任何任务")
    wait.add_argument("--timeout", type=_timeout, default=15)
    wait.add_argument("--since", type=_since, help="旧 status/next 的 state_revision；省略时以启动时为基准")
    args = parser.parse_args(argv)
    try:
        if args.command == "wait":
            result = _wait_for_change(args.project, args.since, args.timeout)
        else:
            snapshot, actions = _observed(args.project)
            if args.command == "status" and args.summary:
                snapshot = _summary(snapshot)
                actions = [{k: row[k] for k in ("stage", "action", "shot_id") if k in row} for row in actions]
            result = ({"status": "observed", **snapshot, **_advisory(actions)} if args.command == "status" else
                      {"status": "observed", "revision": snapshot["revision"],
                       "state_revision": snapshot["state_revision"], **_advisory(actions)})
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        print(json.dumps({"status": "blocked", "error": "无法安全读取工程状态；请检查工程及现有回执。"},
                         ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
