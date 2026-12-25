"""Export an offline storyboard/animatic; no model or rendering service needed."""
import argparse
import json
from pathlib import Path

from ai_studio.core.review.storyboard import continuity_report, export_storyboard


def main(argv=None):
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("project", type=Path, help="project.json 或工程目录")
  parser.add_argument("--audio", type=Path, help="可选：明确授权使用的已有本地音频（不生成或下载）")
  parser.add_argument("--timing", type=Path, help="可选：实际镜头时长 JSON 列表/镜号映射")
  parser.add_argument("--output-dir", default="output/storyboard", help="工程内相对预览输出目录")
  parser.add_argument("--report-only", action="store_true", help="只打印连续性报告，不生成预览")
  args = parser.parse_args(argv)
  path = args.project / "project.json" if args.project.is_dir() else args.project
  root = path.resolve().parent
  try:
    from ai_studio.core.comfy.client import load_json_tolerant
    project = load_json_tolerant(path)
    if args.report_only:
      report = continuity_report(project, root)
      print(json.dumps(report, ensure_ascii=False, indent=2))
      return 0 if report["ok"] else 1
    timing = args.timing
    if timing is None:
      actual = root / "output" / "镜头时长.json"
      if actual.is_file():
        timing = actual
    durations = json.loads(timing.read_text(encoding="utf-8-sig")) if timing else None
    timeline = export_storyboard(project, root, durations=durations,
                                 audio_path=args.audio, output_dir=args.output_dir)
    print(f"{len(timeline['shots'])} 镜 / {timeline['total_duration']:.2f} 秒")
    print(f"离线草稿预演（非正式审批）：{root / args.output_dir / 'index.html'}")
    print(f"时间轴：{root / args.output_dir / 'timeline.json'}")
    print(f"连续性报告：{root / args.output_dir / 'continuity.json'}")
    return 0 if timeline["continuity"]["ok"] else 1
  except (OSError, ValueError, RuntimeError) as exc:
    print(f"预演导出失败：{exc}")
    return 1


if __name__ == "__main__":
  raise SystemExit(main())
