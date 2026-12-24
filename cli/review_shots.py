"""Inspect, select and retry immutable visual candidates for MV or comic."""
import argparse
from pathlib import Path

from core.review.quality import CandidateStore, STAGES, REASONS, _resolve_reference, enabled, QualityPending, validate_quality_project, write_gallery, approve_storyboard
from core.comfy.client import load_json_tolerant


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("project", type=Path, help="工程目录或 project.json")
    sub = p.add_subparsers(dest="action", required=True)
    status = sub.add_parser("status", help="查看所有候选及选择状态")
    status.add_argument("--stage", choices=STAGES)
    gallery = sub.add_parser("gallery", help="导出本地图片/视频候选审核页面")
    gallery.add_argument("--stage", choices=STAGES)
    approval = sub.add_parser("approve-storyboard", help="批准已查看的正式分镜版本")
    approval.add_argument("review_id", nargs="?", help="正式审核页显示的完整版本 ID")
    choose = sub.add_parser("select", help="选择一个当前候选；重跑生产线时才晋升正式素材")
    choose.add_argument("stage", choices=STAGES)
    choose.add_argument("shot", type=int)
    choose.add_argument("candidate")
    choose.add_argument("--from-history", action="store_true",
                        help="明确重选输入一致的历史候选，不生成或覆盖素材")
    retry = sub.add_parser("retry", help="指定单阶段、单镜重试；不删除旧素材")
    retry.add_argument("stage", choices=STAGES)
    retry.add_argument("shot", type=int)
    retry.add_argument("--reason", choices=REASONS, required=True)
    retry.add_argument("--count", type=int, default=1)
    retry.add_argument("--seed", type=int)
    sub.add_parser("approve-reference", help="独立批准已存在的 character_ref_image 或 character_ref.png")
    render = sub.add_parser("render-images", help="仅渲染视觉候选，不启动音频或视频生成")
    render.add_argument("--mode", choices=("mv", "comic"), required=True)
    args = p.parse_args(argv)
    root = args.project if args.project.is_dir() else args.project.parent
    project = load_json_tolerant(root / "project.json")
    if not enabled(project):
        p.error('请在 project.json 设置 "quality": {"enabled": true}')
    c = CandidateStore(root)
    shot_ids = sorted({int(s["shot_id"]) for s in project["shots"]})
    if args.action == "render-images":
        from core.comfy.runner import render_keyframes
        from core.comfy.client import BASE_DIR
        validate_quality_project(project, root)
        shots = sorted(project["shots"], key=lambda s: s["shot_id"])
        try:
            render_keyframes(BASE_DIR / "workflows" / "image" / f"t2i_{args.mode}_api.json", project,
                             shots, root / "keyframes", args.mode)
        except QualityPending as exc:
            print(f"[待审核] {exc}")
            return 2
        print("正式首帧已全部选择并保存")
    elif args.action == "gallery":
        print(write_gallery(root, project, args.stage))
    elif args.action == "approve-storyboard":
        try:
            approve_storyboard(project, root, args.review_id)
        except (ValueError, OSError) as exc:
            print(f"[未批准] {exc}")
            return 1
        print(f"已批准正式分镜版本 {args.review_id}")
    elif args.action in ("select", "retry"):
        if args.stage != "anchor" and args.shot not in shot_ids:
            p.error("工程中不存在该镜头")
        if args.action == "select":
            row = c.select(args.stage, args.shot, args.candidate, from_history=args.from_history)
            print(f"已选择 {row['id']}，下次续跑应用；源候选保持不变")
        else:
            if args.stage == "anchor" and project.get("character_ref_image"):
                p.error("指定外部定妆图不能通过抽卡覆盖，请更换文件并重新 approve-reference")
            req = c.retry(args.stage, args.shot, args.reason, args.count, args.seed)
            print(f"已登记重试 {req['attempt']}，下次续跑生成 {req['count']} 个候选")
    elif args.action == "approve-reference":
        ref = _resolve_reference(root, project.get("character_ref_image")) or root / "character_ref.png"
        c.approve_reference(ref)
        print(f"已批准参考图：{ref.name}")
    else:
        for stage in STAGES:
            if args.stage and stage != args.stage:
                continue
            for sid in ([0] if stage == "anchor" else shot_ids):
                rows = c.candidates(stage, sid)
                context = c.current(stage, sid)
                req = c.request(stage, sid)
                selected = c.selected(stage, sid)
                print(f"{stage} {sid:03d} attempt={req['attempt']} {'已选' if selected else '待选/未生成'}")
                for row in rows:
                    active = context and row["context"] == context["context"] and row["attempt"] == req["attempt"]
                    label = "已选" if selected and row["id"] == selected["id"] else "当前" if active else "历史"
                    print(f"  [{label}] {row['id']} seed={row['seed']} {row['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
