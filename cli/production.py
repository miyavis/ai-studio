"""Explicit per-shot, local visual production. See README for project schema."""
from __future__ import annotations

import argparse
import json

from core.production import pipeline


def main(argv=None):
    parser = argparse.ArgumentParser(description='离线视觉计划与审核；仅明确渲染/超分命令会提交本机 ComfyUI 镜头')
    parser.add_argument('project', help='含 project.json 的工程目录')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('plan', help='只读检查素材、绑定、定时、计划 ID；不会提交渲染')
    for cmd in ('review', 'approve'):
        commands.add_parser(cmd, help='冻结审核页' if cmd == 'review' else '人工批准已查看的版本').add_argument('plan_id')
    for mode in ('render', 'new-take', 'recover','inspect-job'):
        render = commands.add_parser(mode, help={'render':'首次渲染或复用成功候选；不重复提交',
                 'new-take':'明确启动一个新候选', 'recover':'只查询原作业并恢复候选','inspect-job':'GET-only 原作业状态，不取回产物'}[mode])
        render.add_argument('shot_id', type=int)
        if mode in ('recover','inspect-job'):
            render.add_argument('attempt_id')
        render.add_argument('plan_id')
        if mode == 'new-take':
            group=render.add_mutually_exclusive_group()
            group.add_argument('--acknowledge-unconfirmed', help='人工核验本机队列后的未确认尝试 ID')
            group.add_argument('--acknowledge-prior-job',help='旧计划同效果原作业已核验终态的尝试 ID')
    for cmd in ('qc', 'report'):
        sub = commands.add_parser(cmd)
        sub.add_argument('--shot', type=int, help='仅查看一个镜头')
        if cmd == 'qc':
            sub.add_argument('--attempt', help='检查指定候选（须同时指定 --shot）')
        else:
            sub.add_argument('--finished-seconds', type=float, help='已确认的实际成片秒数；未传则不推算每分钟成本')
    repair = commands.add_parser('repair-plan', help='根据已审批候选与人工确认的缺陷生成只读修复方案')
    repair.add_argument('shot_id', type=int)
    repair.add_argument('attempt_id')
    repair.add_argument('defect', choices=('face', 'hand', 'prop', 'pose', 'depth', 'canny', 'identity', 'wardrobe', 'motion', 'timing'))
    repair.add_argument('--workflow', help='已登记的目标工作流 ID')
    repair.add_argument('--repair-assets', help='已人工审批的修复素材 JSON 对象（不读取文件）')
    repair.add_argument('--max-attempts', type=int, default=3, help='本次修复建议的尝试上限')
    lip = commands.add_parser('lip-qc', help='用已批准的对白时间轴和指定视频候选做只读口型代理质检')
    lip.add_argument('shot_id',type=int)
    lip.add_argument('attempt_id')
    evidence = lip.add_mutually_exclusive_group()
    evidence.add_argument('--roi',help='已确认且含候选 video_sha256 的固定口部区域 JSON 对象')
    evidence.add_argument('--observations',help='已确认且候选哈希绑定的观测 JSON 对象')
    video = commands.add_parser('video-qc', help='定向视频时序与相邻同组候选只读质检')
    video.add_argument('shot_id',type=int)
    video.add_argument('attempt_id')
    video.add_argument('--expected-cut',action='store_true',help='人为确认前后镜是有意切换，仅调整衔接解读')
    for mode in ('mouth-repair-plan','mouth-repair-apply'):
        mouth = commands.add_parser(mode,help='规划现有素材口部合成' if mode.endswith('plan') else '执行明确批准的无损口部合成（不生成音频）')
        mouth.add_argument('shot_id',type=int)
        mouth.add_argument('attempt_id')
        if mode.endswith('apply'):
            mouth.add_argument('repair_id')
        mouth.add_argument('--patch',required=True,help='已批准的已存在静音修复视频 JSON 对象')
        mouth.add_argument('--mask',required=True,help='已批准的口部遮罩 JSON 对象')
        mouth.add_argument('--start-frame',required=True,type=int)
        mouth.add_argument('--end-frame',required=True,type=int)
        mouth.add_argument('--lip-review-id', help='此候选 lip-qc 的证据 ID，镜头声明 production.dialogue 时必填')
        mouth.add_argument('--lip-review-evidence', help='lip-qc 返回的 lip_review_evidence 原始 JSON 对象，修复前复验')
        mouth.add_argument('--confirm-lip-defect', action='store_true', help='已人工核对原批准音画并确认需修复；不是模型评分')
    commands.add_parser('forecast-benchmark',help='只读 Qwen 研究预览对照图，不提交生成').add_argument('shot_id',type=int)
    for mode in ('upscale-plan','upscale-render','upscale-recover','upscale-qc','upscale-finish'):
        sub=commands.add_parser(mode, help='原生 Kandinsky 2× 静帧派生；独立审核且无自动重新提交')
        sub.add_argument('shot_id',type=int)
        sub.add_argument('attempt_id',help='原候选 attempt ID')
        if mode!='upscale-plan':sub.add_argument('upscale_id')
        if mode in ('upscale-plan','upscale-render'):sub.add_argument('--creativity',type=int,default=2)
        if mode=='upscale-render':sub.add_argument('--accept-source-review',action='store_true')
        if mode=='upscale-finish':
            sub.add_argument('destination')
            sub.add_argument('--width',type=int);sub.add_argument('--height',type=int)
            sub.add_argument('--look',default='neutral');sub.add_argument('--accept-review',action='store_true')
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
        elif args.command in ('render', 'new-take'):
            res = pipeline.render_shot(args.project, args.shot_id, args.plan_id, new_take=args.command=='new-take',
                                       acknowledge_unconfirmed=getattr(args,'acknowledge_unconfirmed',None),
                                       acknowledge_prior_job=getattr(args,'acknowledge_prior_job',None))
        elif args.command in ('recover','inspect-job'):
            from core.production.shot_recovery import recover_shot,inspect_job
            res = (recover_shot if args.command=='recover' else inspect_job)(args.project, args.shot_id,args.attempt_id,args.plan_id)
        elif args.command=='forecast-benchmark':
            from core.production.forecast import benchmark_plan
            res=benchmark_plan(args.project,args.shot_id)
        elif args.command.startswith('upscale-'):
            from core.production import upscale
            head=(args.project,args.shot_id,args.attempt_id)
            if args.command=='upscale-plan':res=upscale.plan_upscale(*head,creativity=args.creativity)
            elif args.command=='upscale-render':res=upscale.render_upscale(*head,args.upscale_id,creativity=args.creativity,
                                                                       accept_source_review=args.accept_source_review)
            elif args.command=='upscale-recover':res=upscale.recover_upscale(*head,args.upscale_id)
            elif args.command=='upscale-qc':res=upscale.qc_upscale(*head,args.upscale_id)
            else:res=upscale.finish_upscale(*head,args.upscale_id,args.destination,accept_review=args.accept_review,
                                          width=args.width,height=args.height,look=args.look)
        elif args.command in ('qc','report'):
            res = pipeline.inspect_project(args.project, args.shot, report=args.command == 'report',
                                           aid=getattr(args, 'attempt', None),
                                           finished_seconds=getattr(args, 'finished_seconds', None))
        elif args.command == 'repair-plan':
            repair_assets = json.loads(args.repair_assets) if args.repair_assets is not None else None
            res = pipeline.plan_repair(args.project, args.shot_id, args.attempt_id, args.defect,
                                       target_workflow=args.workflow, repair_assets=repair_assets,
                                       max_attempts=args.max_attempts)
        elif args.command in ('lip-qc','video-qc','mouth-repair-plan','mouth-repair-apply'):
            from core.production import video_commands
            if args.command == 'lip-qc':
                res = video_commands.lip_qc(args.project, args.shot_id,args.attempt_id,
                    roi=json.loads(args.roi) if args.roi is not None else None,
                    observations=json.loads(args.observations) if args.observations is not None else None)
            elif args.command == 'video-qc':
                res = video_commands.video_qc(args.project,args.shot_id,args.attempt_id,expected_cut=args.expected_cut)
            else:
                res = video_commands.mouth_repair(args.project,args.shot_id,args.attempt_id,
                    json.loads(args.patch),json.loads(args.mask),start_frame=args.start_frame,end_frame=args.end_frame,
                    repair_id=getattr(args,'repair_id',None), lip_review_id=args.lip_review_id,
                    lip_review_evidence=json.loads(args.lip_review_evidence) if args.lip_review_evidence is not None else None,
                    confirm_lip_defect=args.confirm_lip_defect)
        else:
            res = pipeline.finish_candidate(args.project, args.shot_id, args.attempt_id, args.destination,
                                            width=args.width, height=args.height, look=args.look,
                                            accept_review=args.accept_review, preserve_audio=args.preserve_audio)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
        res = {'status': 'blocked', 'error': str(exc)}
    print(json.dumps(res, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if res.get('status') in ('blocked','failed','needs_review','submitted','unconfirmed','interrupted_before_dispatch') else 0


if __name__ == '__main__':
    raise SystemExit(main())
