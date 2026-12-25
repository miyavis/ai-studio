"""Explicit, nonblocking workbench jobs backed by the existing production commands."""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
from pathlib import Path
import threading
from uuid import uuid4

from ai_studio.core.asset_tasks.ledger import storage
from . import actions, records
from .monitor import monitor

_WORKERS = threading.BoundedSemaphore(2)


class JobConflict(ValueError):
    pass


def _current(root, action):
    from .boundaries import authored_state
    revision, state = authored_state(root)
    if revision != action["revision"] or state != action["state_revision"]:
        raise actions.StaleJob()
    records.require_revision(root, action)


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
        try:
            from .transport import native_loopback_transport
            from .music import MUSIC_JOBS, execute as execute_music

            kind = start["type"]
            local = nullcontext() if kind in {"asset_render_plan", "director_compose", "analysis_create", "soundtrack_mix", "postprocess_render"} else native_loopback_transport()
            with local:
                if kind in MUSIC_JOBS:
                    raw = execute_music(root, start)
                elif kind == "analysis_create":
                    from ai_studio.web.actions.analysis import analyze_job
                    raw = analyze_job(root, start["action"])
                elif kind == "postprocess_render":
                    from ai_studio.web.actions.postprocess import render_job
                    raw = render_job(root, start["action"])
                elif kind == "soundtrack_mix":
                    from ai_studio.web.actions.soundtrack import mix_job
                    raw = mix_job(root, start["action"])
                elif kind == "director_compose":
                    from ai_studio.web.actions.director import compose_job
                    raw = compose_job(root, start["action"])
                else:
                    raw = actions.execute(root, start["action"])
                state, result, error = actions.classify(raw)
        except actions.StaleJob:
            state, result, error = "blocked", None, actions.error_for("stale_revision")
        except ValueError:
            from .progress import dispatch_after_error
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
        if action["type"] == "quality_render_images":
            raise ValueError("旧版图片生成已停用，历史回执仍可查看；请通过导演台初始化并继续，不会重投。")
        from ai_studio.web.reads.paths import root_dir
        root = root_dir(project)
        _current(root, action)
        if not _WORKERS.acquire(blocking=False):
            raise JobConflict("conflict: 工作台并发任务已满")
        with ExitStack() as held:
            from .boundaries import checked_file
            held.callback(_WORKERS.release)
            checked_file(root, records.PROJECT_CLAIM + "/claim.lock", missing_ok=True)
            if not held.enter_context(storage.claim(root, records.PROJECT_CLAIM, create=True)):
                raise JobConflict("conflict: 工程已有工作台任务或审批写入")
            _current(root, action)
            records.receipt_starts(root)  # bound and validate historical receipts before starting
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
        from ai_studio.web.reads.paths import root_dir
        root = root_dir(project)
        records.project_bytes(root)
        from .progress import add_queue_progress
        rows = records.receipt_starts(root)[:100]
        views = [records.view(root, row) for row in rows]
        add_queue_progress(root, rows, views)
        return views


__all__ = ["JobManager", "JobConflict", "monitor"]
