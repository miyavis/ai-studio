"""Experimental native SeedVR2 local manual packets; no automatic GPU dispatch."""
from __future__ import annotations

import argparse
import json

from ai_studio.core.video_sr import import_candidate, preflight, prepare


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("preflight","prepare"):
        p = sub.add_parser(command)
        p.add_argument("export_id")
        p.add_argument("shot_id",type=int)
        p.add_argument("width",type=int)
        p.add_argument("height",type=int)
        p.add_argument("--offset",type=int,default=0,help="镜内起始帧")
        p.add_argument("--frames",type=int,help="单一同镜内5–96帧")
        p.add_argument("--seed",type=int,default=42)
        if command=="prepare":
            p.add_argument("--plan-id",required=True)
    p = sub.add_parser("import")
    p.add_argument("plan_id")
    p.add_argument("prompt_id")
    p.add_argument("sha256")
    a = parser.parse_args(argv)
    try:
        if a.command=="import":
            value=import_candidate(a.project,a.plan_id,a.prompt_id,a.sha256)
        else:
            args=(a.project,a.export_id,a.shot_id,a.width,a.height)
            options=dict(offset=a.offset,frames=a.frames,seed=a.seed)
            value=preflight(*args,**options) if a.command=="preflight" else prepare(*args,a.plan_id,**options)
        print(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False))
        return 0
    except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
        print(json.dumps({"status":"blocked","reason":str(exc)},ensure_ascii=False))
        return 1


if __name__=="__main__":
    raise SystemExit(main())
