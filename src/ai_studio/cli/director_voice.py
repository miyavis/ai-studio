"""Local-only pre-stage for a director's explicit animation dialogue."""
from __future__ import annotations

import argparse
import json

from ai_studio.core.project import director_voice as voice, director_voice_jobs as jobs


def main(argv=None):
    parser = argparse.ArgumentParser(description="导演动画逐镜配音准备、核验导入与人工批准；显式 submit/recover 本机作业")
    parser.add_argument("project")
    commands = parser.add_subparsers(dest="action", required=True)
    for mode in ("plan", "prepare"):
        sub = commands.add_parser(mode)
        sub.add_argument("shot_id", type=int)
        sub.add_argument("--model-dir", required=True)
        sub.add_argument("--voice-model", choices=("design", "custom"), required=True)
        sub.add_argument("--seed", type=int)
        sub.add_argument("--attempt-nonce", help="运行器 v2 明确尝试 nonce，32 位小写十六进制")
        if mode == "prepare":
            sub.add_argument("--project-revision", required=True)
            sub.add_argument("--plan-id", required=True)
            sub.add_argument("--confirm-authorized", action="store_true")
    for mode in ("submit", "recover", "job-status"):
        sub = commands.add_parser(mode)
        sub.add_argument("plan_id")
    history = commands.add_parser("import-history")
    history.add_argument("plan_id")
    history.add_argument("prompt_id")
    source = commands.add_parser("import-audio")
    source.add_argument("shot_id", type=int)
    source.add_argument("path")
    source.add_argument("sha256")
    source.add_argument("--project-revision", required=True)
    source.add_argument("--confirm-authorized", action="store_true")
    approval = commands.add_parser("approve")
    approval.add_argument("candidate_id")
    approval.add_argument("sha256")
    approval.add_argument("--project-revision", required=True)
    approval.add_argument("--offset", type=float, required=True)
    approval.add_argument("--duration", type=float, required=True)
    approval.add_argument("--windows", required=True, help="明确审核的镜头局部发声窗口 JSON 列表")
    approval.add_argument("--confirm-listened", action="store_true")
    approval.add_argument("--decision-ref", help="独立 Agent 核听的授权决策 JSON")
    approval.add_argument("--replace", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action == "plan":
            result = voice.plan(args.project, args.shot_id, args.model_dir, args.voice_model, seed=args.seed, attempt_nonce=args.attempt_nonce)
        elif args.action == "prepare":
            result = voice.prepare(args.project, args.shot_id, args.model_dir, args.voice_model,
                                   project_revision=args.project_revision, plan_id=args.plan_id,
                                   seed=args.seed, confirm_authorized=args.confirm_authorized, attempt_nonce=args.attempt_nonce)
        elif args.action in ("submit", "recover", "job-status"):
            method = {"submit": jobs.submit, "recover": jobs.recover, "job-status": jobs.status}[args.action]
            result = method(args.project, args.plan_id)
        elif args.action == "import-history":
            result = voice.import_history(args.project, args.plan_id, args.prompt_id)
        elif args.action == "import-audio":
            result = voice.import_audio(args.project, args.shot_id, args.path, args.sha256,
                                        project_revision=args.project_revision, authorized=args.confirm_authorized)
        else:
            result = voice.approve(args.project, args.candidate_id, args.sha256,
                                   project_revision=args.project_revision, offset_seconds=args.offset,
                                   duration_seconds=args.duration, windows=json.loads(args.windows),
                                   confirmed_listen=args.confirm_listened, replace=args.replace,
                                   decision_ref=json.loads(args.decision_ref) if args.decision_ref else None)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
