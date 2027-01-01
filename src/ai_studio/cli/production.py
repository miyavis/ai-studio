"""Explicit per-shot, local visual production. See README for project schema."""
from __future__ import annotations

import argparse
import json

from ai_studio.core.production import pipeline


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="MV / 漫剧统一导演入口；预览、审核和合成不提交 ComfyUI 作业",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""常用委托（Agent 按实际用户授权与当前状态推进）：
  status、init             查看状态、预览初始化
  authorize、run、run-status  记录真实授权、运行、只读查看
  decide、resume、revoke    登记实际观察、续作、撤销授权

按需低层（不绕过既有许可、审核、恢复和交付门禁）：
  规划/首帧：plan review approve render new-take advance reopen
  恢复/复用：inspect-job recover adopt-stills adopt-videos
  质检/修复：qc report repair-plan lip-qc video-qc video-visual-review
              mouth-repair-plan mouth-repair-apply
  对白候选：take-plan take-prepare take-stage take-review take-import
  漫剧后期：animatic episode-qc layer-plan layer-apply layer-promote
             editorial-register mix-register
  静帧增强：upscale-plan upscale-render upscale-recover upscale-qc upscale-finish
  研究/交付：forecast-benchmark finish compose audience-review

查看精确参数：python -m ai_studio.cli.production PROJECT COMMAND --help
Agent 续作先读取 workbench_status PROJECT status --summary；不重复提交。
""",
    )
    parser.add_argument('project', help='含 project.json 的工程目录')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    status = commands.add_parser('status', description='只读说明当前生产阶段及旧工程迁移方式')
    status.add_argument('--kind', choices=('mv', 'comic'))
    status.add_argument('--run-id', help='只读指定作品运行记录')
    authorize = commands.add_parser('authorize', description='记录用户明确授予的作品级授权（禁止代造权利）')
    authorize.add_argument('--spec', required=True, help='完整授权 JSON 对象')
    authorize.add_argument('--project-revision', required=True)
    for cmd in ('run', 'resume', 'run-status'):
        sub=commands.add_parser(cmd, description='显式授权运行/继续/查看')
        sub.add_argument('run_id')
        if cmd!='run-status':
            sub.add_argument('--choice', help='当前固定动作的结构化 JSON 参数')
            sub.add_argument('--decision-ref', help='记录的实际 Agent 决策引用 JSON')
            sub.add_argument('--steps',type=int,default=20)
            sub.add_argument('--wall-seconds',type=int,default=60)
    decide=commands.add_parser('decide',description='记录 Agent 已实际观察的确切候选/计划证据')
    decide.add_argument('run_id')
    decide.add_argument('--action',required=True)
    decide.add_argument('--binding',required=True)
    decide.add_argument('--project-revision',required=True)
    decide.add_argument('--state-revision',required=True)
    decide.add_argument('--observation',required=True)
    decide.add_argument('--conclusion',choices=('approve','reject','retry'),default='approve')
    revoke=commands.add_parser('revoke',description='撤销当前作品运行授权')
    revoke.add_argument('run_id')
    revoke.add_argument('--reason',required=True)
    init = commands.add_parser('init', description='预览、或按当前工程版本应用统一导演初始化')
    init.add_argument('--kind', choices=('mv', 'comic'), required=True)
    init.add_argument('--project-revision', help='仅传完整当前工程 SHA 才写入；否则预览')
    for mode in ('advance', 'compose'):
        sub = commands.add_parser(mode, description='选定全部正式首帧并进入视频阶段' if mode == 'advance'
                               else '合成明确选择的已审视频与定稿音轨，不覆盖成片')
        sub.add_argument('plan_id')
        sub.add_argument('--selection', required=True, help='JSON 映射：镜号到已检查过的候选尝试 ID')
        if mode == 'compose':
            sub.add_argument('--destination', required=True, help='工程 output 下新 MP4 路径')
            sub.add_argument('--draft', action='store_true', help='草片仅存 output/drafts，不登记正式交付')
            sub.add_argument('--mix-id', help='明确选择当前计划、全部选片及双人核听绑定的正式整轨混音 ID')
    reopen = commands.add_parser('reopen', description='显式返回首帧阶段，保留历史候选与审批')
    reopen.add_argument('--project-revision', required=True)
    for mode in ('take-plan', 'take-prepare', 'take-stage', 'take-review', 'take-import'):
        sub = commands.add_parser(mode, description='严格 Pika 口型：准备/核验已批准首帧与源音频，不自动提交作业')
        sub.add_argument('shot_id', type=int)
        if mode != 'take-plan':
            sub.add_argument('--take-plan-id', required=True)
        if mode in ('take-review', 'take-import'):
            sub.add_argument('--prompt-id', required=True)
            sub.add_argument('--video-sha256', required=True)
        if mode == 'take-import':
            sub.add_argument('plan_id', help='当前已批准的导演视频计划 ID')
    adopt = commands.add_parser('adopt-stills', description='明确采用未变化镜头的原首帧候选，仅登记独立来源证据')
    adopt.add_argument('plan_id')
    adopt.add_argument('--selection', required=True, help='镜号到原计划 plan_id 和 attempt_id 的 JSON 对象')
    adopt_video = commands.add_parser('adopt-videos', description='Explicitly reuse approved original Pika candidates')
    adopt_video.add_argument('plan_id')
    adopt_video.add_argument('--selection', required=True, help='Exact approved video_carry_forward JSON mapping')
    commands.add_parser('plan', description='只读检查素材、绑定、定时、计划 ID；不会提交渲染')
    for cmd in ('review', 'approve'):
        commands.add_parser(cmd, description='冻结审核页' if cmd == 'review' else '人工批准已查看的版本').add_argument('plan_id')
    for mode in ('render', 'new-take', 'recover','inspect-job'):
        render = commands.add_parser(mode, description={'render':'首次渲染或复用成功候选；不重复提交',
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
    repair = commands.add_parser('repair-plan', description='根据已审批候选与人工确认的缺陷生成只读修复方案')
    repair.add_argument('shot_id', type=int)
    repair.add_argument('attempt_id')
    repair.add_argument('defect', choices=('face', 'hand', 'prop', 'pose', 'depth', 'canny', 'identity', 'wardrobe', 'motion', 'timing'))
    repair.add_argument('--workflow', help='已登记的目标工作流 ID')
    repair.add_argument('--repair-assets', help='已人工审批的修复素材 JSON 对象（不读取文件）')
    repair.add_argument('--max-attempts', type=int, default=3, help='本次修复建议的尝试上限')
    lip = commands.add_parser('lip-qc', description='用已批准的对白时间轴和指定视频候选做只读口型代理质检')
    lip.add_argument('shot_id',type=int)
    lip.add_argument('attempt_id')
    evidence = lip.add_mutually_exclusive_group()
    evidence.add_argument('--roi',help='已确认且含候选 video_sha256 的固定口部区域 JSON 对象')
    evidence.add_argument('--observations',help='已确认且候选哈希绑定的观测 JSON 对象')
    video = commands.add_parser('video-qc', description='定向视频时序与相邻同组候选只读质检')
    video.add_argument('shot_id',type=int)
    video.add_argument('attempt_id')
    video.add_argument('--expected-cut',action='store_true',help='人为确认前后镜是有意切换，仅调整衔接解读')
    for mode in ('mouth-repair-plan','mouth-repair-apply'):
        mouth = commands.add_parser(mode,description='规划现有素材口部合成' if mode.endswith('plan') else '执行明确批准的无损口部合成（不生成音频）')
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
    commands.add_parser('forecast-benchmark',description='只读 Qwen 研究预览对照图，不提交生成').add_argument('shot_id',type=int)
    for mode in ('upscale-plan','upscale-render','upscale-recover','upscale-qc','upscale-finish'):
        sub=commands.add_parser(mode, description='原生 Kandinsky 2× 静帧派生；独立审核且无自动重新提交')
        sub.add_argument('shot_id',type=int)
        sub.add_argument('attempt_id',help='原候选 attempt ID')
        if mode!='upscale-plan':sub.add_argument('upscale_id')
        if mode in ('upscale-plan','upscale-render'):sub.add_argument('--creativity',type=int,default=2)
        if mode=='upscale-render':sub.add_argument('--accept-source-review',action='store_true')
        if mode=='upscale-finish':
            sub.add_argument('destination')
            sub.add_argument('--width',type=int);sub.add_argument('--height',type=int)
            sub.add_argument('--look',default='neutral');sub.add_argument('--accept-review',action='store_true')
    finish = commands.add_parser('finish', description='对已审核的候选做本地收尾（默认静音），不覆盖文件')
    finish.add_argument('shot_id', type=int)
    finish.add_argument('attempt_id', help='render 返回的候选尝试 ID')
    finish.add_argument('destination', help='工程内新文件，例如 output/final/shot01.png')
    finish.add_argument('--width', type=int)
    finish.add_argument('--height', type=int)
    finish.add_argument('--look', default='neutral')
    finish.add_argument('--accept-review', action='store_true', help='确认已人工检查主观效果，不跳过技术失败')
    finish.add_argument('--preserve-audio', action='store_true', help='只复制原有、已获授权的输入音轨')
    for cmd in ("animatic", "episode-qc"):
        sub = commands.add_parser(cmd, description="漫剧选片动态分镜预览" if cmd == "animatic" else "漫剧选片整集审片")
        sub.add_argument("plan_id")
        sub.add_argument("--selection", required=True, help="镜号到已检查候选 attempt_id 的 JSON 对象")
        if cmd == "episode-qc":
            sub.add_argument("--mouth", help="镜号到视频摘要绑定的 roi 或 observations 的 JSON 对象")
            sub.add_argument("--partial", action="store_true", help="只审所选已生成镜头，不跨缺镜比较切点，也不批准整集")
    for cmd in ("layer-plan", "layer-apply"):
        sub = commands.add_parser(cmd, description="漫剧固定机位分层合成，输出独立静音候选")
        sub.add_argument("shot_id", type=int)
        sub.add_argument("attempt_id")
        sub.add_argument("--overlay", required=True, help="已批准的同帧长静音图层 JSON")
        sub.add_argument("--mask", required=True, help="已批准的灰度 PNG JSON")
        sub.add_argument("--start-frame", required=True, type=int)
        sub.add_argument("--end-frame", required=True, type=int)
        if cmd == "layer-apply":
            sub.add_argument("layer_id")
    promote = commands.add_parser("layer-promote", description="登记已验真分层候选；不代替逐镜双审")
    promote.add_argument("shot_id", type=int)
    promote.add_argument("attempt_id", help="当前计划原生底片尝试 ID")
    promote.add_argument("layer_id")
    promote.add_argument("--sha256", required=True, help="layer-apply 输出视频的 SHA-256")
    editorial = commands.add_parser("editorial-register", description="登记明确授权的完整编辑替换镜，保留原生候选，仍需正式视觉双审")
    editorial.add_argument("shot_id", type=int)
    editorial.add_argument("attempt_id", help="当前批准计划的原生底片尝试 ID")
    editorial.add_argument("plan_id")
    editorial.add_argument("--spec", required=True, help="完整替换镜授权、编辑说明、素材及产物 SHA JSON 对象")
    mix = commands.add_parser("mix-register", description="登记当前镜头选片绑定、实际核听通过的完整立体声混音")
    mix.add_argument("plan_id")
    mix.add_argument("--selection", required=True, help="全部正式视觉 GO 的镜号到尝试 ID 映射")
    mix.add_argument("--spec", required=True, help="整轨、对白、原创/授权声音来源、时间窗及双人核听 JSON")
    visual = commands.add_parser("video-visual-review", description="实际观看并独立复审后登记准确候选的视觉GO")
    visual.add_argument("shot_id", type=int)
    visual.add_argument("attempt_id")
    visual.add_argument("--sha256", required=True, help="已实际观看的视频摘要")
    visual.add_argument("--notes", required=True, help="主审核实际观察")
    visual.add_argument("--independent-notes", required=True, help="独立复审实际观察")
    visual.add_argument("--exit-state", help="可选，实际剪出帧的接戏状态 JSON 对象")
    audience = commands.add_parser("audience-review", description="只读定位整片节奏和声音复看点，不写入验收")
    audience.add_argument("--export-id", help="指定当前工程对应的正式母版收据 ID；省略时只读分镜")
    args = parser.parse_args(argv)
    try:
        if args.command == "audience-review":
            from ai_studio.core.production.audience import review
            res = review(args.project, args.export_id)
        elif args.command == "video-visual-review":
            from ai_studio.core.production.visual_review import record_go
            observed = json.loads(args.exit_state) if args.exit_state is not None else None
            if args.exit_state is not None and not isinstance(observed, dict):
                raise ValueError("--exit-state 须为 JSON 对象")
            res = record_go(args.project, args.shot_id, args.attempt_id, sha256=args.sha256,
                            notes=args.notes, independent_notes=args.independent_notes, exit_state=observed)
        elif args.command in ("animatic", "episode-qc"):
            from ai_studio.core.production import episode
            selected = json.loads(args.selection)
            if args.command == "animatic":
                res = episode.animatic(args.project, args.plan_id, selected)
            else:
                res = episode.episode_qc(args.project, args.plan_id, selected,
                                         json.loads(args.mouth) if args.mouth else None, partial=args.partial)
        elif args.command in ("layer-plan", "layer-apply"):
            from ai_studio.core.production.layers import layer
            res = layer(args.project, args.shot_id, args.attempt_id, json.loads(args.overlay),
                        json.loads(args.mask), args.start_frame, args.end_frame,
                        layer_id=getattr(args, "layer_id", None))
        elif args.command == 'layer-promote':
            from ai_studio.core.production.layer_candidates import promote
            res = promote(args.project, args.shot_id, args.attempt_id, args.layer_id, args.sha256)
        elif args.command == "editorial-register":
            from ai_studio.core.production.editorial_candidates import register
            res = register(args.project, args.shot_id, args.attempt_id, args.plan_id, json.loads(args.spec))
        elif args.command == "mix-register":
            from ai_studio.core.production.editorial_mix import register
            res = register(args.project, args.plan_id, json.loads(args.selection), json.loads(args.spec))
        elif args.command == 'authorize':
            from ai_studio.core.project.decision import create_run_authorization
            res=create_run_authorization(args.project,json.loads(args.spec),expected_revision=args.project_revision)
        elif args.command == 'decide':
            from ai_studio.core.project.decision import record_decision
            res=record_decision(args.project,args.run_id,args.action,json.loads(args.binding),
                 project_revision=args.project_revision,state_revision=args.state_revision,
                 observation=json.loads(args.observation),conclusion=args.conclusion)
        elif args.command == 'revoke':
            from ai_studio.core.project.decision import revoke
            res=revoke(args.project,args.run_id,reason=args.reason)
        elif args.command in ('run','resume','run-status') or args.command=='status' and args.run_id:
            from ai_studio.core.production import runner
            if args.command in ('run-status','status'):
                res=runner.status(args.project,args.run_id)
            else:
                res=runner.run(args.project,args.run_id,choice=json.loads(args.choice) if args.choice else None,
                               decision_ref=json.loads(args.decision_ref) if args.decision_ref else None,
                               steps=args.steps,wall_seconds=args.wall_seconds)
        elif args.command == 'status':
            from ai_studio.core.production.director_job import director_status
            res = director_status(args.project, kind=args.kind)
        elif args.command == 'init':
            from ai_studio.core.project.director_init import initialize
            res = initialize(args.project, args.kind, project_revision=args.project_revision)
        elif args.command in ('advance', 'compose', 'reopen'):
            from ai_studio.core.production import director_job
            if args.command == 'advance':
                res = director_job.advance(args.project, args.plan_id, json.loads(args.selection))
            elif args.command == 'compose':
                res = director_job.compose(args.project, args.plan_id, json.loads(args.selection), args.destination,
                                           draft=args.draft, **({'mix_id': args.mix_id} if args.mix_id else {}))
            else:
                res = director_job.reopen(args.project, args.project_revision)
        elif args.command.startswith('take-'):
            from ai_studio.core.comfy.runner import video_dialogue as take
            from ai_studio.core.comfy.runner.video_dialogue_finish import review_take
            from ai_studio.core.production.director_take import import_take
            if args.command == 'take-plan':
                res = take.plan_take(args.project, args.shot_id)
                if 'director' not in res:
                    raise ValueError('此入口仅用于已批准的统一导演计划')
            elif args.command == 'take-import':
                res = import_take(args.project, args.shot_id, args.plan_id, args.take_plan_id,
                                  args.prompt_id, args.video_sha256)
            else:
                active = take.plan_take(args.project, args.shot_id)
                if 'director' not in active or active['plan_id'] != args.take_plan_id:
                    raise ValueError('不匹配当前已批准的统一导演口型计划')
                entry = {'take-prepare': take.prepare_take, 'take-stage': take.stage_take, 'take-review': review_take}
                tail = (args.prompt_id, args.video_sha256) if args.command == 'take-review' else ()
                res = entry[args.command](args.project, args.shot_id, args.take_plan_id, *tail)
        elif args.command == 'adopt-videos':
            from ai_studio.core.production.video_adoption import adopt_videos
            res=adopt_videos(args.project,args.plan_id,json.loads(args.selection))
        elif args.command == 'adopt-stills':
            from ai_studio.core.production.still_adoption import adopt_stills
            res=adopt_stills(args.project,args.plan_id,json.loads(args.selection))
        elif args.command == 'plan':
            res = pipeline.plan_project(args.project)
        elif args.command in ('review', 'approve'):
            res = pipeline.review_project(args.project, args.plan_id, approve=args.command == 'approve')
        elif args.command in ('render', 'new-take'):
            res = pipeline.render_shot(args.project, args.shot_id, args.plan_id, new_take=args.command=='new-take',
                                       acknowledge_unconfirmed=getattr(args,'acknowledge_unconfirmed',None),
                                       acknowledge_prior_job=getattr(args,'acknowledge_prior_job',None))
        elif args.command in ('recover','inspect-job'):
            from ai_studio.core.production.shot_recovery import recover_shot,inspect_job
            res = (recover_shot if args.command=='recover' else inspect_job)(args.project, args.shot_id,args.attempt_id,args.plan_id)
        elif args.command=='forecast-benchmark':
            from ai_studio.core.production.forecast import benchmark_plan
            res=benchmark_plan(args.project,args.shot_id)
        elif args.command.startswith('upscale-'):
            from ai_studio.core.production import upscale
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
            from ai_studio.core.production import video_commands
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
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, ArithmeticError) as exc:
        res = {'status': 'blocked', 'error': str(exc)}
    print(json.dumps(res, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if res.get('status') in ('blocked','failed','migration_required','needs_review','submitted','unconfirmed','interrupted_before_dispatch','interrupted','needs_choice','needs_decision','waiting','paused') else 0


if __name__ == '__main__':
    raise SystemExit(main())
