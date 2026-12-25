"""Offline Lanczos and motion-interpolated approved director movie derivatives."""
from __future__ import annotations

import argparse
import json
from ai_studio.core import postprocess


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="读取已完成导出演绎收据目录，不启动处理")
    for mode in ("plan", "render"):
        sub = commands.add_parser(mode)
        sub.add_argument("export_id")
        sub.add_argument("--profile", choices=tuple(postprocess.PROFILES), default="source")
        sub.add_argument("--fps", choices=("source","48","60"), default="source")
        sub.add_argument("--method", choices=postprocess.METHODS, default="lanczos")
        sub.add_argument("--destination", required=True)
        if mode == "render":
            sub.add_argument("--plan-id", required=True)
    args=parser.parse_args(argv)
    try:
        if args.command == "status":
            result=postprocess.status(args.project)
        else:
            options={"profile":args.profile,"fps":args.fps if args.fps=="source" else int(args.fps),
                     "method":args.method,"destination":args.destination}
            if args.command=="render":
                options["plan_id"]=args.plan_id
            result=getattr(postprocess,args.command)(args.project,args.export_id,**options)
    except (ValueError,OSError,TypeError,RuntimeError,KeyError,ArithmeticError) as exc:
        result={"status":"blocked","error":str(exc)}
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 2 if result.get("status") in ("blocked","destination_exists") else 0


if __name__ == "__main__":
    raise SystemExit(main())
