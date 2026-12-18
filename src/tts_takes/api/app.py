"""FastAPI Audio Lab Studio application, localhost security guards, SSE stream, and static SPA hosting."""

import asyncio
import contextlib
import functools
import os
import re
import sys
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__, projects, specs
from ..project import Project
from . import access, watcher
from .events import EventBus, JobManager, format_sse
from .routes_agents import router as agents_router
from .routes_fs import MAX_REF_BYTES
from .routes_fs import router as fs_router
from .routes_hub import router as hub_router
from .routes_notebooks import router as notebooks_router
from .routes_projects import router as projects_router

# Only names that always mean this computer. (The tests add TestClient's "testserver" in tests/conftest.py: here it
# would be a name a network's DNS could point at another machine first, and at this one after: DNS rebinding.)
LOCAL_HOSTS = frozenset({'localhost', '127.0.0.1', '[::1]'})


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


def _split_host(host_header: str) -> tuple[str, str]:
    """(name, port) of a Host header ('' when it names no port); an IPv6 name keeps its brackets."""
    host = (host_header or '').split(',', 1)[0].strip().lower()
    if host.startswith('['):
        name, _, rest = host.partition(']')
        return name + ']', rest[1:] if rest.startswith(':') else ''
    name, sep, port = host.rpartition(':')
    return (name, port) if sep else (host, '')


def _is_local_host(host_header: str) -> bool:
    host = _split_host(host_header)[0]
    return host in LOCAL_HOSTS or host.endswith('.localhost')


def _is_same_origin(origin_header: str, host_header: str, scheme: str) -> bool:
    """Whether a change may come from this page: a browser names the page that sends it (Origin), and that must be the
    studio itself, the same scheme, name and port (Vite's dev server on 5173 passes the Host on, so its
    page counts too). Another page on this computer, on any other port, may not change anything here. A request with
    no Origin did not come from a web page (curl, the tests) and passes."""
    if not origin_header:
        return True
    try:
        parsed = urlparse(origin_header)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme != scheme or scheme not in ('http', 'https') or not parsed.hostname:
        return False  # "null" (a file, a sandboxed frame) included
    default = 443 if parsed.scheme == 'https' else 80
    name = parsed.hostname.lower()
    if ':' in name:  # urlparse drops the brackets of an IPv6 address
        name = f'[{name}]'
    host_name, host_port = _split_host(host_header)
    if host_port and (not host_port.isascii() or not host_port.isdigit() or len(host_port) > 5):
        return False
    return name == host_name and (port if port is not None else default) == (int(host_port) if host_port else default)


#: Sent with every answer. The studio's page loads only its own files and talks only to this server; no other page may
#: show it in a frame (clicks there would be the studio's own and pass the Origin check), load its files or audio, or
#: keep a handle on its window.
SECURITY_HEADERS = {
    'Content-Security-Policy': (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; "
        "connect-src 'self'; font-src 'self'; worker-src 'self'; manifest-src 'self'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
    'X-Frame-Options': 'DENY',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Cross-Origin-Opener-Policy': 'same-origin',
    'Cross-Origin-Resource-Policy': 'same-origin',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), hid=(), bluetooth=()',
}


def _fetched_by_the_studio(method, headers) -> bool:
    """Resource isolation by Fetch Metadata: a browser says where a request comes from (Sec-Fetch-Site). Another site,
    or another page on this computer (same-site: another port), may open the studio in a tab of its own, and nothing
    more: no frame, no <img>/<audio>/<script> of its files, no request. Without these headers (curl, the tests, a
    browser too old to send them) the Host and Origin checks decide alone."""
    site = headers.get('sec-fetch-site')
    if not site or site in ('same-origin', 'none'):
        return True
    navigating = headers.get('sec-fetch-mode') == 'navigate' and headers.get('sec-fetch-dest') == 'document'
    return navigating and method in ('GET', 'HEAD')  # a link to the studio, never a form posted to it


#: The largest request body: a reference clip and the form around it, else a page's JSON. Checked before the body is
#: read (the server cuts a body off at the Content-Length it declares), so an endless or huge upload is never parsed.
MAX_BODY = 1024 * 1024


def _too_big(method, path, headers):
    """A refusal for a body that is too large or has no declared length, else None."""
    if method in ('GET', 'HEAD', 'OPTIONS'):
        return None
    if 'chunked' in headers.get('transfer-encoding', '').lower():
        return JSONResponse({'error': 'send the body with its length (Content-Length)'}, status_code=411)
    limit = MAX_REF_BYTES + 64 * 1024 if path.endswith('/refs/upload') else MAX_BODY
    length = headers.get('content-length', '0')
    if not length.isdigit() or int(length) > limit:
        mb = MAX_REF_BYTES // (1024 * 1024)
        detail = f'reference clip exceeds {mb} MB limit' if limit > MAX_BODY else 'request body too large'
        return JSONResponse({'error': detail, 'detail': detail}, status_code=413)
    return None


def _harden(response, path):
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if path.startswith('/api/'):
        response.headers.setdefault('Cache-Control', 'no-store')  # audio sets its own (private) caching
    return response


def create_app(initial_config=None, watch_external=True, token=None, on_shutdown=()) -> FastAPI:
    """The studio. With `watch_external`, changes made to registered projects outside it (an MCP agent, the terminal,
    Obsidian) reach open pages as `project_changed` events while the server runs (see watcher.py). `token` is the
    secret its link carries (access.py); without one (Docker's `uvicorn --factory`) it makes one and logs the link.
    `on_shutdown` runs when the server stops, also on SIGTERM (after which uvicorn ends the process by the signal)."""
    specs.configured_classes_only = True  # a request's engine name never imports a module of its choosing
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
            for done in on_shutdown:
                done()
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(
        title='tts-takes Audio Lab', version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.state.bus = bus
    app.state.access_token = token or access.new_token()
    if token is None and access.REQUIRED:
        base = 'http://localhost:8765'
        print(f'tts-takes Studio: open {access.link(base, app.state.access_token)}', file=sys.stderr, flush=True)
        print('  (with Docker: on the port you published; the link changes each time the studio starts)', file=sys.stderr)
    app.state.jobs = jobs
    app.state.activity = activity
    app.state.watcher = project_watcher
    if initial_config:
        projects.remember(os.path.abspath(initial_config))

    @app.middleware('http')
    async def localhost_guard(request: Request, call_next):
        path = request.url.path
        if not _is_local_host(request.headers.get('host', '')):
            return _harden(JSONResponse({'error': 'not a local address'}, status_code=403), path)
        if not _fetched_by_the_studio(request.method, request.headers):
            return _harden(JSONResponse({'error': 'only the studio page may use this'}, status_code=403), path)
        if path == access.SESSION_PATH:  # the link: its token becomes this browser's cookie
            return _harden(access.sign_in(request, app.state.access_token), path)
        if access.REQUIRED and path not in access.PUBLIC_PATHS and not access.signed_in(request, app.state.access_token):
            return _harden(access.refusal(path), path)
        if request.method not in ('GET', 'HEAD'):
            if not _is_same_origin(request.headers.get('origin', ''), request.headers.get('host', ''), request.url.scheme):
                return _harden(JSONResponse({'error': 'cross-origin mutations are blocked'}, status_code=403), path)
        refused = _too_big(request.method, path, request.headers)
        if refused is not None:
            return _harden(refused, path)
        changing = watcher.mutated_project(request.method, path)
        if changing:  # the studio's own change: not "external" when the watcher sees it (before and after)
            activity.touch(changing)
        try:
            return _harden(await call_next(request), path)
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

    @app.get('/healthz', include_in_schema=False)
    def healthz():
        """That a studio answers here, and nothing about it: open without the link (access.PUBLIC_PATHS)."""
        return {'tts_takes': True}

    @app.get('/p/{pid}', include_in_schema=False)
    @app.get('/p/{pid}/', include_in_schema=False)
    def project_bookmark(pid: str):
        """Keep bookmarks from the original listening page working."""
        if not re.fullmatch(r'[0-9a-f]{10}', pid):
            return JSONResponse({'error': 'not found'}, status_code=404)
        return RedirectResponse(f'/projects/{pid}', status_code=308)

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
                '<html><body>'  # no inline style: the Content-Security-Policy allows the studio's own files only
                '<h2>tts-takes Audio Lab backend is running</h2>'
                '<p>Build the studio UI with <code>cd web &amp;&amp; npm ci --ignore-scripts &amp;&amp; npm run build</code>, '
                'or run <code>npm run dev</code> on port 5173.</p></body></html>',
                status_code=200,
            )

    return app


def serve_studio(config_path=None, port=8765, host='127.0.0.1'):
    import uvicorn

    if config_path:
        Project(config_path)  # fail early on broken config
    name = 'localhost' if host == '127.0.0.1' else host
    path = f'/projects/{projects.pid(config_path)}' if config_path else '/'
    token = access.new_token()
    access.save_token(port, token)  # for `tts-takes listen` to open this studio again
    print(f'Audio Lab Studio: {access.link(f"http://{name}:{port}", token, path)}   (Ctrl+C to stop)', flush=True)
    print('  This link signs a browser in until the studio stops. Keep it to yourself.', flush=True)
    forget = functools.partial(access.forget_token, port, token)  # no stale secret left behind, however it stops
    try:
        app = create_app(config_path, token=token, on_shutdown=[forget])
        uvicorn.run(app, host=host, port=port, log_level='warning', server_header=False)
    finally:
        forget()
