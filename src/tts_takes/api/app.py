"""FastAPI Audio Lab Studio application, localhost security guards, SSE stream, and static SPA hosting."""

import asyncio
import contextlib
import os
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__, projects
from ..project import Project
from . import watcher
from .events import EventBus, JobManager, format_sse
from .routes_agents import router as agents_router
from .routes_fs import router as fs_router
from .routes_hub import router as hub_router
from .routes_notebooks import router as notebooks_router
from .routes_projects import router as projects_router

LOCAL_HOSTS = {'localhost', '127.0.0.1', '[::1]', 'testserver'}


def _web_dist_dir():
    # Repo layout: <repo>/src/tts_takes/api/app.py -> <repo>/web/dist
    here = os.path.dirname(os.path.abspath(__file__))
    repo_dist = os.path.normpath(os.path.join(here, '..', '..', '..', 'web', 'dist'))
    if os.path.isdir(repo_dist) and os.path.isfile(os.path.join(repo_dist, 'index.html')):
        return repo_dist
    pkg_dist = os.path.join(here, 'dist')
    if os.path.isdir(pkg_dist) and os.path.isfile(os.path.join(pkg_dist, 'index.html')):
        return pkg_dist
    return None


def _is_local_host(host_header: str) -> bool:
    host = (host_header or '').split(',', 1)[0].strip().lower()
    if host.startswith('['):
        host = host.split(']', 1)[0] + ']'
    else:
        host = host.rsplit(':', 1)[0]
    return host in LOCAL_HOSTS or host.endswith('.localhost')


def _is_local_origin(origin_header: str) -> bool:
    if not origin_header:
        return True
    parsed = urlparse(origin_header)
    host = (parsed.hostname or '').lower()
    return host in {'localhost', '127.0.0.1', '::1'} or host.endswith('.localhost')


def create_app(initial_config=None, watch_external=True) -> FastAPI:
    """The studio. With `watch_external`, changes made to registered projects outside it (an MCP agent, the terminal,
    Obsidian) reach open pages as `project_changed` events while the server runs (see watcher.py)."""
    bus = EventBus()
    jobs = JobManager(bus)
    activity = watcher.StudioActivity(jobs)
    project_watcher = watcher.ProjectWatcher()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(watcher.watch(bus, project_watcher, activity)) if watch_external else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title='tts-takes Audio Lab', version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.bus = bus
    app.state.jobs = jobs
    app.state.activity = activity
    app.state.watcher = project_watcher
    if initial_config:
        projects.remember(os.path.abspath(initial_config))

    @app.middleware('http')
    async def localhost_guard(request: Request, call_next):
        if not _is_local_host(request.headers.get('host', '')):
            return JSONResponse({'error': 'not a local address'}, status_code=403)
        if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            if not _is_local_origin(request.headers.get('origin', '')):
                return JSONResponse({'error': 'cross-origin mutations are blocked'}, status_code=403)
        changing = watcher.mutated_project(request.method, request.url.path)
        if changing:  # the studio's own change: not "external" when the watcher sees it (before and after)
            activity.touch(changing)
        try:
            return await call_next(request)
        finally:
            if changing:
                activity.touch(changing)

    app.include_router(projects_router)
    app.include_router(notebooks_router)
    app.include_router(hub_router)
    app.include_router(fs_router)
    app.include_router(agents_router)

    @app.get('/api/events')
    async def sse_events(request: Request):
        loop = asyncio.get_running_loop()
        q = bus.subscribe(loop)

        async def stream():
            try:
                yield format_sse('hello', {'version': __version__})
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        item = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield format_sse(item['event'], item['data'])
                    except asyncio.TimeoutError:
                        yield ': keepalive\n\n'
            finally:
                bus.unsubscribe(q)

        return StreamingResponse(
            stream(),
            media_type='text/event-stream',
            headers={'Cache-Control': 'no-cache', 'Connection': 'keep-alive', 'X-Accel-Buffering': 'no'},
        )

    dist = _web_dist_dir()
    if dist:
        assets = os.path.join(dist, 'assets')
        if os.path.isdir(assets):
            app.mount('/assets', StaticFiles(directory=assets), name='assets')

        @app.get('/{full_path:path}')
        def serve_spa(full_path: str):
            if full_path.startswith('api/'):
                return JSONResponse({'error': 'not found'}, status_code=404)
            candidate = os.path.realpath(os.path.join(dist, full_path))
            if candidate.startswith(os.path.realpath(dist) + os.sep) and os.path.isfile(candidate):
                return FileResponse(candidate)
            return FileResponse(os.path.join(dist, 'index.html'))
    else:

        @app.get('/{full_path:path}')
        def missing_ui(full_path: str):
            if full_path.startswith('api/'):
                return JSONResponse({'error': 'not found'}, status_code=404)
            return HTMLResponse(
                '<html><body style="font-family:system-ui;background:#0d0e12;color:#e4e4e7;padding:48px">'
                '<h2>tts-takes Audio Lab backend is running</h2>'
                '<p>Build the studio UI with <code>cd web &amp;&amp; npm install &amp;&amp; npm run build</code>, '
                'or run <code>npm run dev</code> on port 5173.</p></body></html>',
                status_code=200,
            )

    return app


def serve_studio(config_path=None, port=8765, host='127.0.0.1'):
    import uvicorn

    if config_path:
        Project(config_path)  # fail early on broken config
    name = 'localhost' if host == '127.0.0.1' else host
    where = f'http://{name}:{port}/projects/{projects.pid(config_path)}' if config_path else f'http://{name}:{port}/'
    print(f'Audio Lab Studio: {where}   (Ctrl+C to stop)', flush=True)
    uvicorn.run(create_app(config_path), host=host, port=port, log_level='warning')
