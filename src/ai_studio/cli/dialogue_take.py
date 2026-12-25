"""Explicit recorded-dialogue take: prepare, manually render, verify, then mux originals."""
from __future__ import annotations

import argparse
import json
import sys

from ai_studio.core.comfy.runner.video_dialogue import plan_take,prepare_take,stage_take
from ai_studio.core.comfy.runner.video_dialogue_finish import finish_take,review_take


def main(argv=None):
    cmd=argparse.ArgumentParser(description='严格绑定已有对白的独立单镜头入口；不会提交生成作业')
    cmd.add_argument('project')
    sub=cmd.add_subparsers(dest='action',required=True)
    for name in ('plan','prepare','stage','review','finish'):
        p=sub.add_parser(name); p.add_argument('shot',type=int)
        if name!='plan':p.add_argument('--plan-id',required=True)
        if name=='review':
            group=p.add_mutually_exclusive_group(); group.add_argument('--roi',type=json.loads); group.add_argument('--observations',type=json.loads)
        if name in ('finish','review'):
            p.add_argument('--prompt-id',required=True)
            p.add_argument('--video-sha256',required=True)
    args=cmd.parse_args(argv)
    try:
        if args.action=='plan':result=plan_take(args.project,args.shot)
        elif args.action=='prepare':result=prepare_take(args.project,args.shot,args.plan_id)
        elif args.action=='stage':result=stage_take(args.project,args.shot,args.plan_id)
        elif args.action=='review':result=review_take(args.project,args.shot,args.plan_id,args.prompt_id,args.video_sha256,roi=args.roi,observations=args.observations)
        else:result=finish_take(args.project,args.shot,args.plan_id,args.prompt_id,args.video_sha256)
    except (OSError,ValueError,RuntimeError,KeyError,TypeError) as e:
        print(json.dumps({'status':'blocked','error':str(e)},ensure_ascii=False),file=sys.stderr)
        return 2
    print(json.dumps(result,indent=2,ensure_ascii=False))
    return 2 if result.get('status')=='blocked' else 0

if __name__=='__main__':
    sys.exit(main())
