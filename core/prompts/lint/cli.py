"""Command-line prompt and workflow validator."""
from __future__ import annotations

from .diagnostics import enforce, findings_text
from .project import lint_project
from .workflow import lint_workflow
import json
import re
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="project.json 与工作流参数的 GPU 前拦截检查")
    ap.add_argument("project", help="project.json 路径")
    ap.add_argument("--workflows", default="", help="逗号分隔的 kind=path，如 t2i=workflows/image/t2i_comic_api.json")
    ap.add_argument("--mode", default="error", choices=("error", "warn", "off"))
    ap.add_argument(
        "--video-mode", default="i2va",
        choices=("i2va", "fl2va", "pika_ref2va"),
    )
    ap.add_argument("--production-kind", choices=("mv", "comic"),
                    help="指定实际生产入口，以便预检使用相同的 Pika 音轨用途")
    ap.add_argument("--out", default="", help="把完整报告写入文件（Windows 控制台中文会乱码）")
    args = ap.parse_args(argv)

    raw = Path(args.project).read_text(encoding="utf-8-sig")
    proj = json.loads(re.sub(r"^\ufeff", "", raw))
    findings = lint_project(proj, video_mode=args.video_mode, production_kind=args.production_kind)
    music = proj.get("music") or {}
    bgm_seed = music.get("seed") if isinstance(music, dict) else None
    for pair in filter(None, args.workflows.split(",")):
        kind, _, path = pair.partition("=")
        wf = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        findings += lint_workflow(wf, kind.strip(), bgm_seed=bgm_seed)
    report = f"{args.project}\n{findings_text(findings)}"
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
    print(report)
    try:
        enforce(findings, mode=args.mode, source=args.project)
    except ValueError as exc:
        print(f"  {exc}")
        return 1
    return 0
