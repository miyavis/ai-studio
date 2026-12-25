"""Local approved-song analysis, beat/lyric timing draft and explicit application."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ai_studio.core.music_analysis import analyze, analysis_status, apply_analysis, read_analysis


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("analyze", help="只分析定稿本地音频，不写项目")
    modes = run.add_mutually_exclusive_group()
    modes.add_argument("--transcript", help="已授权的工程内绑定定稿 SHA/approval ID 的字幕 JSON")
    modes.add_argument("--local-asr-model", help="已安装 faster-whisper 本地模型目录，不下载、不上传")
    sub.add_parser("status")
    view = sub.add_parser("show")
    view.add_argument("analysis_id")
    apply = sub.add_parser("apply", help="只填空白字段，不批准")
    apply.add_argument("analysis_id")
    apply.add_argument("project_revision")
    apply.add_argument("--fields", nargs="+", choices=("sections", "markers", "phrases", "captions"))
    args = parser.parse_args(argv)
    try:
        if args.command == "analyze":
            result = analyze(args.project, transcript=args.transcript, local_asr_model=args.local_asr_model)
        elif args.command == "status":
            result = analysis_status(args.project)
        elif args.command == "show":
            result = read_analysis(args.project, args.analysis_id)
        else:
            result = apply_analysis(args.project, args.analysis_id, args.project_revision, fields=args.fields)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 1 if result["status"] == "blocked" else 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
