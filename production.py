"""Explicit per-shot, local visual production. See README for project schema."""
from __future__ import annotations

import argparse
import json

from core import production_pipeline as pipeline


def main(argv=None):
    parser = argparse.ArgumentParser(description='离线视觉计划与审核；仅 render 命令会提交本机 ComfyUI 镜头')
    parser.add_argument('project', help='含 project.json 的工程目录')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('plan', help='只读检查素材、绑定、定时、计划 ID；不会提交渲染')
    for cmd in ('review', 'approve'):
        commands.add_parser(cmd, help='冻结审核页' if cmd == 'review' else '人工批准已查看的版本').add_argument('plan_id')
    render = commands.add_parser('render', help='渲染一个已批准的镜头；重复运行将启动新尝试')
    render.add_argument('shot_id', type=int)
    render.add_argument('plan_id')
    for cmd in ('qc', 'report'):
        sub = commands.add_parser(cmd)
        sub.add_argument('--shot', type=int, help='仅查看一个镜头')
        if cmd == 'qc':
            sub.add_argument('--attempt', help='检查指定候选（须同时指定 --shot）')
        else:
            sub.add_argument('--finished-seconds', type=float, help='已确认的实际成片秒数；未传则不推算每分钟成本')
    finish = commands.add_parser('finish', help='对已审核的候选做本地收尾（默认静音），不覆盖文件')
    finish.add_argument('shot_id', type=int)
    finish.add_argument('attempt_id', help='render 返回的候选尝试 ID')
    finish.add_argument('destination', help='工程内新文件，例如 output/final/shot01.png')
    finish.add_argument('--width', type=int)
    finish.add_argument('--height', type=int)
    finish.add_argument('--look', default='neutral')
    finish.add_argument('--accept-review', action='store_true', help='确认已人工检查主观效果，不跳过技术失败')
    finish.add_argument('--preserve-audio', action='store_true', help='只复制原有、已获授权的输入音轨')
    args = parser.parse_args(argv)
    try:
        if args.command == 'plan':
            res = pipeline.plan_project(args.project)
        elif args.command in ('review', 'approve'):
            res = pipeline.review_project(args.project, args.plan_id, approve=args.command == 'approve')
        elif args.command == 'render':
            res = pipeline.render_shot(args.project, args.shot_id, args.plan_id)
        elif args.command in ('qc','report'):
            res = pipeline.inspect_project(args.project, args.shot, report=args.command == 'report',
                                           aid=getattr(args, 'attempt', None),
                                           finished_seconds=getattr(args, 'finished_seconds', None))
        else:
            res = pipeline.finish_candidate(args.project, args.shot_id, args.attempt_id, args.destination,
                                            width=args.width, height=args.height, look=args.look,
                                            accept_review=args.accept_review, preserve_audio=args.preserve_audio)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
        res = {'status': 'blocked', 'error': str(exc)}
    print(json.dumps(res, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if res.get('status') in ('blocked','failed','needs_review') else 0


if __name__ == '__main__':
    raise SystemExit(main())
