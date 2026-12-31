"""Launch the optional browser workbench; it never starts a generation job itself."""
import argparse
import sys
from pathlib import Path
from ai_studio.paths import REPO_ROOT


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--projects-root", type=Path,
                        default=REPO_ROOT / "projects",
                        help="本地工程根目录，包含 mv/、short/ 与 comic/；不扫描其他路径")
    parser.add_argument("--port", type=int, default=8765, help="回环端口（默认 8765）")
    ns = parser.parse_args(argv)
    if not 1024 <= ns.port <= 65535:
        parser.error("端口必须在 1024–65535")
    try:
        import uvicorn
        from ai_studio.web.app import create_app
        app = create_app(ns.projects_root)
    except ImportError as exc:
        print("请先在 AI Studio 的 Python 环境执行 python -m pip install -r requirements/web.txt", file=sys.stderr)
        print(f"缺少工作台依赖: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"无法启动: {exc}", file=sys.stderr)
        return 2
    print(f"AI Studio 工作台: http://127.0.0.1:{ns.port} （仅本机）", flush=True)
    # No reload/debug, no remote forwarded headers, only one worker (local job ownership).
    uvicorn.run(app, host="127.0.0.1", port=ns.port, proxy_headers=False, workers=1, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
