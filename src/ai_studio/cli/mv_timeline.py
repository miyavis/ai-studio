"""审阅、批准 MV 音乐切点与独立歌词字幕（不生成音乐）。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ai_studio.core.music_timeline import approve_timeline, plan_timeline, timeline_status


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="project.json 或工程目录")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", help="核对定稿、镜头帧窗、段落、节拍/乐句与独立字幕")
    sub.add_parser("status", help="只读检查当前时间轴审批状态")
    approve = sub.add_parser("approve", help="人工确认 plan 后明确批准完整时间轴 ID")
    approve.add_argument("timeline_id")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            result = plan_timeline(args.project)
        elif args.command == "status":
            result = timeline_status(args.project)
        else:
            result = approve_timeline(args.project, args.timeline_id)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 1 if result.get("status") == "blocked" else 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
