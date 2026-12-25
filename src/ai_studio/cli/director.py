"""Plan or export CPU-only storyboard previs; never submit a ComfyUI prompt."""
import argparse
import json

from ai_studio.core.director.previs import export_previs, plan_previs


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project',help='directory containing project.json')
    commands=parser.add_subparsers(dest='command',required=True)
    previs=commands.add_parser('previs',help='export layout, pose and depth proxy images')
    previs.add_argument('shot_id',type=int)
    previs.add_argument('--plan-only',action='store_true',help='validate and print intent only; write nothing')
    dialogue=commands.add_parser('dialogue',help='read-only dialogue timing and approved recording preflight')
    dialogue.add_argument('shot_id',type=int)
    args=parser.parse_args(argv)
    try:
        if args.command == 'dialogue':
            from ai_studio.core.director.dialogue import plan_project_dialogue
            result=plan_project_dialogue(args.project,args.shot_id)
        else:
            result=(plan_previs if args.plan_only else export_previs)(args.project,args.shot_id)
    except (ValueError,OSError) as exc:
        result={'status':'blocked','error':str(exc)}
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 2 if result['status']=='blocked' else 0


if __name__=='__main__':
    raise SystemExit(main())
