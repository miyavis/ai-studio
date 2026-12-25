"""Local FastAPI workbench: UI/routes, not a second production engine."""
from __future__ import annotations

import asyncio
import json
import secrets
import threading
import time
from pathlib import Path
from ai_studio.paths import REPO_ROOT

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from starlette.responses import FileResponse, StreamingResponse, JSONResponse
from starlette.staticfiles import StaticFiles

from ai_studio.web.reads import model as read_model
from ai_studio.web.actions import service as actions
from ai_studio.web.jobs.manager import JobManager, monitor
from ai_studio.web.jobs.next_actions import next_actions
from ai_studio.web.http_security import allowed_request, read_action, SECURITY_HEADERS
from ai_studio.web.media_http import serve_media

ROOT = REPO_ROOT
STATIC = Path(__file__).resolve().parent / "static"


def create_app(projects_root: Path | str = ROOT / "projects") -> FastAPI:
    """Construct an optional, unprivileged app. No work is started by reading it."""
    root = Path(projects_root).expanduser().absolute()
    # Do not silently trust symlinked or device roots. External projects can be
    # deliberately moved into this root or launched with --projects-root.
    if root.resolve() != root or (root.exists() and not root.is_dir()):
        raise ValueError("项目根目录必须是真实目录，不允许符号链接")
    token = secrets.token_urlsafe(32)
    jobs = JobManager()
    app = FastAPI(title="AI Studio Workbench", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.projects_root = root
    app.state.jobs = jobs
    event_slots = threading.BoundedSemaphore(8)
    cache_lock = threading.Lock()
    cached_monitor = {"at": -1000.0, "data": None}

    @app.middleware("http")
    async def security(request: Request, call_next):
        denied = allowed_request(request, token)
        if denied is not None:
            return denied
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    def safe_error(exc):
        return str(exc).replace(str(root), "<项目目录>").replace(str(ROOT), "<AI Studio>")[:600]

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse({"status": "blocked", "error": str(exc.detail)[:600]}, status_code=exc.status_code)

    def project_path(project_id):
        if not isinstance(project_id, str) or not project_id or len(project_id) > 500:
            raise HTTPException(400, "工程 ID 无效")
        try:
            return read_model.resolve_project(root, project_id)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise HTTPException(404, "工程不存在或路径不安全") from exc

    def invoke(fn, *args):
        try:
            return fn(*args)
        except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
            conflict = isinstance(exc, getattr(actions, "ActionConflict", ())) or "conflict" in str(exc).lower()
            raise HTTPException(409 if conflict else 400, safe_error(exc)) from exc

    @app.get("/")
    def home():
        return FileResponse(STATIC / "index.html", media_type="text/html")

    # Only repo-owned assets are hosted here, not project review HTML.
    app.mount("/static", StaticFiles(directory=STATIC, follow_symlink=False), name="static")

    @app.get("/api/session")
    def session():
        return {"token": token}

    @app.get("/api/projects")
    def projects():
        if not root.exists():
            return {"projects": [], "message": "项目目录尚未创建；请将已有 mv/comic 工程保存在指定项目根目录。"}
        return {"projects": invoke(read_model.discover_projects, root)}

    def with_next(path):
        data = invoke(read_model.project_snapshot, path)
        advisory = invoke(next_actions, data, path)
        return {**data, "next_actions": advisory, "next_status": "needs_action" if advisory else "no_advice"}

    @app.get("/api/project")
    def snapshot(project: str):
        return with_next(project_path(project))

    @app.get("/api/next")
    def next_step(project: str):
        data = with_next(project_path(project))
        return {"status": "observed", **{key: data[key] for key in
                    ("revision", "state_revision", "next_actions", "next_status")}}

    @app.api_route("/api/media", methods=["GET", "HEAD"])
    def media(request: Request, project: str, path: str, sha256: str | None = None):
        directory = project_path(project)
        return serve_media(request, directory, path, expected_sha256=sha256)

    @app.get("/api/music/source")
    def music_source(project: str, path: str):
        from ai_studio.web.reads.music import audio_input
        return invoke(audio_input, project_path(project), path)

    @app.get("/api/soundtrack/series")
    def series_audio(project: str):
        from ai_studio.web.reads.series_audio import inventory
        return invoke(inventory, project_path(project))

    @app.get("/api/soundtrack/series-source")
    def series_sound_source(project: str, path: str):
        from ai_studio.web.reads.series_audio import source
        return invoke(source, project_path(project), path)

    @app.api_route("/api/soundtrack/series-media", methods=["GET", "HEAD"])
    def series_media(request: Request, project: str, path: str, sha256: str):
        from ai_studio.web.reads.series_audio import open_series_media
        return serve_media(request, project_path(project), path, expected_sha256=sha256,
                           opener=open_series_media)

    @app.get("/api/monitor")
    def monitoring():
        with cache_lock:
            if time.monotonic() - cached_monitor["at"] >= 2:
                cached_monitor["data"] = invoke(monitor)
                cached_monitor["at"] = time.monotonic()
            return cached_monitor["data"]

    @app.get("/api/jobs")
    def list_jobs(project: str):
        return {"jobs": invoke(jobs.status, project_path(project))}

    @app.post("/api/action")
    async def action(request: Request, project: str):
        path = project_path(project)
        data = await read_action(request)
        return await run_in_threadpool(invoke, actions.execute_action, path, data)

    @app.post("/api/jobs", status_code=202)
    async def start(request: Request, project: str):
        path = project_path(project)
        data = await read_action(request)
        return await run_in_threadpool(invoke, jobs.start, path, data)

    @app.get("/api/events")
    async def events(request: Request, project: str):
        directory = project_path(project)
        if not event_slots.acquire(blocking=False):
            raise HTTPException(429, "实时连接已达上限；请稍后重试")
        async def generate():
            previous = None
            deadline = time.monotonic() + 90
            try:
                while not await request.is_disconnected() and time.monotonic() < deadline:
                    try:
                        # Agent and UI observe the same state hash without any writes.
                        state_func = getattr(read_model, "observation_revision", None) or read_model.state_revision
                        if state_func:
                            ident = await run_in_threadpool(state_func, directory)
                        else:
                            snap = await run_in_threadpool(read_model.project_snapshot, directory)
                            ident = snap["state_revision"]
                        if ident != previous:
                            previous = ident
                            yield "event: change\ndata: " + json.dumps({"observation_revision": ident}) + "\n\n"
                        else:
                            yield ": heartbeat\n\n"
                    except (ValueError, RuntimeError, OSError, KeyError, TypeError):
                        yield "event: change\ndata: {\"status\":\"unavailable\"}\n\n"
                        break
                    await asyncio.sleep(4)
            finally:
                event_slots.release()
        return StreamingResponse(generate(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return app
