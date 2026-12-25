"""Explicit, nonblocking workbench jobs backed by the existing production commands."""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
from pathlib import Path
import threading
from subprocess import SubprocessError
from uuid import uuid4

from core.asset_tasks.ledger import storage
from . import job_actions as actions, job_records as records
from .job_monitor import monitor

_WORKERS = threading.BoundedSemaphore(2)


class JobConflict(ValueError):
    pass


def _current(root, action):
    from .job_boundaries import authored_state
    revision, state = authored_state(root)
    if revision != action["revision"] or state != action["state_revision"]:
        raise actions.StaleJob()
    records.require_revision(root, action)


def _launch_legacy(root, start):
    import subprocess
    import sys
    from .job_legacy import LEGACY_CHILD_LIMIT, launch_marker

    launch_marker(root, start)
    # Dedicated interpreter isolates transport restrictions from other work;
    # no user-supplied executable, argv fragments, shell, stdout or stderr.
    module_root = Path(__file__).resolve().parent.parent
    subprocess.run([sys.executable, "-m", "web.job_legacy", str(root), start["job_id"]],
                   cwd=module_root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=LEGACY_CHILD_LIMIT, check=False)
    if records.read_result(root, start) is None:
        records.write_result(root, start, "uncertain", error=actions.error_for("dispatch_uncertain"))


def _run(root, start, leases):
    with leases:
        try:
            _current(root, start["action"])
        except actions.StaleJob:
            records.write_result(root, start, "blocked", error=actions.error_for("stale_revision"))
            return
        except (OSError, ValueError, KeyError, TypeError):
            records.write_result(root, start, "blocked", error=actions.error_for("blocked"))
            return
        if start["type"] == "quality_render_images":
            try:
                _launch_legacy(root, start)
            except (OSError, RuntimeError, SubprocessError, ValueError):
                if records.read_result(root, start) is None:
                    records.write_result(root, start, "uncertain", error=actions.error_for("dispatch_uncertain"))
            return
        try:
            from .job_transport import native_loopback_transport
            local = nullcontext() if start["type"] == "asset_render_plan" else native_loopback_transport()
            with local:
                state, result, error = actions.classify(actions.execute(root, start["action"]))
        except actions.StaleJob:
            state, result, error = "blocked", None, actions.error_for("stale_revision")
        except ValueError:
            from .job_progress import dispatch_after_error
            dispatch = dispatch_after_error(root, start)
            if dispatch is None:
                state, result, error = "blocked", None, actions.error_for("blocked")
            else:
                state, result, error = actions.classify(dispatch)
        except Exception:
            state, result, error = "uncertain", None, actions.error_for("dispatch_uncertain")
        records.write_result(root, start, state, result=result, error=error)


class JobManager:
    """Durable job starts; one explicit action at a time per project, no auto-retry."""

    def start(self, project: Path, action: dict) -> dict:
        action = actions.validate_action(action)
        from .read_paths import root_dir
        root = root_dir(project)
        _current(root, action)
        if not _WORKERS.acquire(blocking=False):
            raise JobConflict("conflict: 工作台并发任务已满")
        with ExitStack() as held:
            from .job_boundaries import checked_file
            held.callback(_WORKERS.release)
            checked_file(root, records.PROJECT_CLAIM + "/claim.lock", missing_ok=True)
            if not held.enter_context(storage.claim(root, records.PROJECT_CLAIM, create=True)):
                raise JobConflict("conflict: 工程已有工作台任务或审批写入")
            _current(root, action)
            starts = records.receipt_starts(root)
            if action["type"] == "quality_render_images":
                from .job_legacy import require_legacy, check_no_ambiguous_legacy
                require_legacy(root, action)
                check_no_ambiguous_legacy(root, starts)
            job_id = uuid4().hex
            if not held.enter_context(storage.claim(root, records.job_prefix(job_id), create=True)):
                raise JobConflict("conflict: 工作台任务 ID 已占用")
            start = records.write_start(root, job_id, action)
            initial = records.view(root, start)
            leases = held.pop_all()
            thread = threading.Thread(target=_run, args=(root, start, leases),
                                      daemon=True, name="workbench-" + job_id[:8])
            try:
                thread.start()
            except BaseException:
                with leases:
                    records.write_result(root, start, "failed", error=actions.error_for("failed"))
                raise
            return initial

    def status(self, project: Path) -> list[dict]:
        from .read_paths import root_dir
        root = root_dir(project)
        records.project_bytes(root)
        from .job_progress import add_queue_progress
        rows = records.receipt_starts(root)[:100]
        views = [records.view(root, row) for row in rows]
        add_queue_progress(root, rows, views)
        return views


__all__ = ["JobManager", "JobConflict", "monitor"]
