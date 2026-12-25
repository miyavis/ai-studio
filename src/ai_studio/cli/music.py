"""Create, audition and explicitly lock local project soundtrack candidates."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from ai_studio.core import music
from ai_studio.core.music.config import MODES


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, epilog="ACE-Step LoRA: set music.lora in project.json, then preflight; "
        "null disables it. ACE Music · https://acemusic.ai")
    parser.add_argument("project_dir", type=Path, help="工程目录（包含 project.json）")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="列出候选、回收状态和当前定稿")
    sub.add_parser("routes", help="列出支持路线、实际模型文件和许可；不表示本机已安装")
    for name in ("preflight", "render"):
        action = sub.add_parser(name, help="仅查询本机节点和权重" if name == "preflight" else "提交一次显式原创音频生成")
        action.add_argument("route_id", choices=[row["route_id"] for row in music.routes()])
        action.add_argument("--mode", choices=MODES, default="song")
        action.add_argument("--seed", type=int)
        if name == "render":
            action.add_argument("--confirm-original", action="store_true")
            action.add_argument("--accept-license", action="store_true")
    recover = sub.add_parser("recover", help="只读查询 ComfyUI 历史，恢复确切的原作业而不重发")
    recover.add_argument("candidate_id")
    abandon = sub.add_parser("abandon", help="人工核对后仅结束本地未确认跟踪（不取消远端，不重投）")
    abandon.add_argument("candidate_id")
    abandon.add_argument("pending_sha256")
    abandon.add_argument("--checked-queue-history", action="store_true")
    abandon.add_argument("--reason", required=True)
    imported = sub.add_parser("import", help="导入已有授权的工程内 WAV、FLAC 或 MP3")
    imported.add_argument("path", help="工程相对路径")
    imported.add_argument("sha256", help="用户已核对原音频文件的 SHA-256")
    imported.add_argument("--authorized", action="store_true")
    imported.add_argument("--mode", choices=MODES, default="song")
    approve = sub.add_parser("approve", help="经人工试听后锁定主音轨，不生成音乐")
    approve.add_argument("candidate_id")
    approve.add_argument("sha256", help="试听候选文件的 SHA-256")
    approve.add_argument("--replace", action="store_true")
    approve.add_argument("--expected-approval-id", help="替换定稿时必须引用当前 approval_id")
    args = parser.parse_args(argv)
    root = args.project_dir
    try:
        if args.command == "routes":
            result = music.routes()
        elif args.command == "status":
            result = music.status(root)
        elif args.command == "preflight":
            result = music.preflight(root, args.route_id, mode=args.mode, seed=args.seed)
        elif args.command == "render":
            result = music.render(root, args.route_id, mode=args.mode, seed=args.seed,
                                  confirm_original=args.confirm_original, accept_license=args.accept_license)
        elif args.command == "recover":
            result = music.recover(root, args.candidate_id)
        elif args.command == "abandon":
            result = music.abandon(root, args.candidate_id, args.pending_sha256,
                                   checked_queue_history=args.checked_queue_history, reason=args.reason)
        elif args.command == "import":
            result = music.import_audio(root, args.path, args.sha256, authorized=args.authorized, mode=args.mode)
        else:
            result = music.approve(root, args.candidate_id, args.sha256, replace=args.replace,
                                   expected_approval_id=args.expected_approval_id)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False))
        if isinstance(result, dict):
            if result.get("state") == "failed":
                return 1
            if result.get("state") in ("submitted", "unconfirmed", "interrupted"):
                return 2
        return 0
    except music.MusicError as exc:
        print(f"音乐制作中断：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
