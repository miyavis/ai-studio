"""Explicit, offline soundtrack library and scene/shot sound timeline commands."""
from __future__ import annotations

import argparse
import json
from ai_studio.core import soundtrack


def main(argv=None):
    p=argparse.ArgumentParser(description="动画场次音乐素材库、Cue 时间轴、人工审批与本地混音")
    p.add_argument("project")
    sub=p.add_subparsers(dest="command",required=True)
    for name in ("status","plan"):
        sub.add_parser(name)
    source=sub.add_parser("import")
    source.add_argument("asset_id")
    source.add_argument("path")
    source.add_argument("sha256")
    source.add_argument("--confirm-authorized",action="store_true")
    source.add_argument("--series-source",action="store_true")
    candidate=sub.add_parser("import-candidate")
    candidate.add_argument("asset_id")
    candidate.add_argument("candidate_id")
    candidate.add_argument("sha256")
    candidate.add_argument("--confirm-authorized",action="store_true")
    asset=sub.add_parser("approve-asset")
    asset.add_argument("asset_id")
    asset.add_argument("sha256")
    for name in ("approve","mix"):
        parser=sub.add_parser(name)
        parser.add_argument("plan_id")
    args=p.parse_args(argv)
    try:
        op=args.command
        if op=="import":
            result=soundtrack.import_asset(args.project,args.asset_id,args.path,args.sha256,
                                           authorized=args.confirm_authorized,series=args.series_source)
        elif op=="import-candidate":
            result=soundtrack.import_candidate(args.project,args.asset_id,args.candidate_id,args.sha256,
                                               authorized=args.confirm_authorized)
        elif op=="approve-asset":
            result=soundtrack.approve_asset(args.project,args.asset_id,args.sha256)
        elif op in ("approve","mix"):
            result=(soundtrack.approve if op=="approve" else soundtrack.mix)(args.project,args.plan_id)
        else:
            result=(soundtrack.status if op=="status" else soundtrack.plan)(args.project)
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
        return 0
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,OverflowError) as exc:
        print(json.dumps({"status":"blocked","reason":str(exc)},ensure_ascii=False))
        return 2


if __name__=="__main__":
    raise SystemExit(main())
