"""Asset task planning, explicit candidate approval, and isolated still-image rendering."""
import argparse
import json
from ai_studio.core.asset_tasks.commands import plan, candidate_action
from ai_studio.core.asset_tasks.render import plan_asset_render, render_asset, recover_asset


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project',help='包含 project.json 的工程目录')
    commands=parser.add_subparsers(dest='command',required=True)
    commands.add_parser('plan',help='只读素材任务DAG与依赖闸门')
    commands.add_parser('status',help='同时读取不可变尝试与审批记录')
    commands.add_parser('flow',help='读取 MV 或动画阶段闸门与具体下一步命令')
    for action in ('render-plan','render','recover','review','approve','promote'):
        cmd=commands.add_parser(action)
        cmd.add_argument('task_id')
        if action=='render': cmd.add_argument('render_plan_id')
        if action in ('recover','review','approve','promote'): cmd.add_argument('attempt_id')
        if action=='recover': cmd.add_argument('render_plan_id')
        if action in ('approve','promote'): cmd.add_argument('approval_id')
        if action=='promote':
            cmd.add_argument('--apply',action='store_true',help='显式将批准候选登记到 visual_assets，保留可恢复备份')
            cmd.add_argument('--supersede',action='store_true',help='仅替换同一精确版本的旧批准标志，保留旧文件')
    args=parser.parse_args(argv)
    try:
        if args.command in ('plan','status'): result=plan(args.project,history=args.command=='status')
        elif args.command=='flow':
            from ai_studio.core.asset_tasks.flows import plan_flow
            result=plan_flow(args.project)
        elif args.command=='render-plan': result=plan_asset_render(args.project,args.task_id)
        elif args.command=='render': result=render_asset(args.project,args.task_id,args.render_plan_id)
        elif args.command=='recover': result=recover_asset(args.project,args.task_id,args.attempt_id,args.render_plan_id)
        else: result=candidate_action(args.project,args.task_id,args.attempt_id,args.command,
            getattr(args,'approval_id',None),apply=getattr(args,'apply',False),supersede=getattr(args,'supersede',False))
    except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
        result={'status':'blocked','error':str(exc)}
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 2 if result.get('status') in ('blocked','failed','disabled','unconfirmed') else 0


if __name__=='__main__': raise SystemExit(main())
