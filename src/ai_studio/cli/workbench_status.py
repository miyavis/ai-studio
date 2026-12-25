"""Read-only Agent contract for a local project; no server or FastAPI required."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import time

from ai_studio.web.jobs.next_actions import next_actions
from ai_studio.web.reads.model import project_snapshot, state_revision

_MAX_WAIT = 60
_REVISION = re.compile(r"[0-9a-f]{64}\Z")


def _observed(project):
    snapshot = project_snapshot(project)
    return snapshot, next_actions(snapshot, project.absolute())


def _advisory(actions):
    return {"next_actions": actions, "next_status": "needs_action" if actions else "no_advice"}


def _wait_for_change(project, since, timeout):
    deadline = time.monotonic() + timeout
    since = state_revision(project) if since is None else since
    while True:
        latest = state_revision(project)
        if latest != since:
            snapshot, actions = _observed(project)
            if snapshot["state_revision"] != since:
                return {"status": "changed", "revision": snapshot["revision"],
                        "state_revision": snapshot["state_revision"], **_advisory(actions)}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"status": "timeout", "state_revision": latest}
        time.sleep(min(remaining, 0.5))


def _timeout(raw):
    try:
        n = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("timeout 需要 0–60 秒整数") from exc
    if not 0 <= n <= _MAX_WAIT:
        raise argparse.ArgumentTypeError("timeout 需要 0–60 秒整数")
    return n


def _since(raw):
    if not _REVISION.fullmatch(raw):
        raise argparse.ArgumentTypeError("--since 需要完整的 state_revision")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="读取当前工程、审批及候选快照")
    commands.add_parser("next", help="只报告建议动作；不会执行命令或提交任务")
    wait = commands.add_parser("wait", help="最多等待指定秒数，不批准或恢复任何任务")
    wait.add_argument("--timeout", type=_timeout, default=15)
    wait.add_argument("--since", type=_since, help="旧 status/next 的 state_revision；省略时以启动时为基准")
    args = parser.parse_args(argv)
    try:
        if args.command == "wait":
            result = _wait_for_change(args.project, args.since, args.timeout)
        else:
            snapshot, actions = _observed(args.project)
            result = ({"status": "observed", **snapshot, **_advisory(actions)} if args.command == "status" else
                      {"status": "observed", "revision": snapshot["revision"],
                       "state_revision": snapshot["state_revision"], **_advisory(actions)})
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        print(json.dumps({"status": "blocked", "error": "无法安全读取工程状态；请检查工程及现有回执。"},
                         ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
