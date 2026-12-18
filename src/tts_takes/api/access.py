"""Who may use the studio: whoever opened it with its link.

Each time Studio starts it makes a new secret (the token). `tts-takes listen` opens the browser at /api/session with
it, the studio answers with a cookie that only this site gets and sends the page on without the token in the address.
Every other request needs that cookie, so another account on this computer, a container that reaches its port, or any
program that does not have the link is turned away (the browser-facing checks in app.py stop other web pages).

The token is kept, for `tts-takes listen` to open a running studio again, in a file in the private run folder that
only you can read (engine_client.run_dir).
"""

import hmac
import os
import re
import secrets
from urllib.parse import urlencode

#: The tests' clients get in without the link (tests/conftest.py), as they use the "testserver" host name.
REQUIRED = True
SESSION_PATH = '/api/session'
PUBLIC_PATHS = frozenset({'/healthz'})  # "a studio is running here", for `tts-takes listen` and Docker's health check


def new_token():
    return secrets.token_urlsafe(32)


def link(base, token, next_path='/'):
    """The address that signs a browser in and then opens `next_path`."""
    return f'{base}{SESSION_PATH}?{urlencode({"token": token, "next": next_path})}'


def token_file(port):
    from ..engine_client import run_dir

    return os.path.join(run_dir(), f'studio-{int(port)}.token')


def save_token(port, token):
    path = token_file(port)
    tmp = f'{path}.{os.getpid()}'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(token)
    os.replace(tmp, path)


def read_token(port):
    try:
        with open(token_file(port), encoding='utf-8') as f:
            return f.read().strip() or None
    except OSError:
        return None


def forget_token(port, token):
    """Remove the file if it is still this studio's (a newer one on the same port keeps its own)."""
    if read_token(port) == token:
        try:
            os.remove(token_file(port))
        except OSError:
            pass


def cookie_name(host_header):
    """One cookie per port: two studios on one computer do not sign each other out."""
    m = re.search(r':(\d+)$', host_header or '')
    return f'tts_takes_{m.group(1) if m else "80"}'


def _same(a, b):
    return bool(a) and bool(b) and hmac.compare_digest(a.encode(), b.encode())


def signed_in(request, token):
    return _same(request.cookies.get(cookie_name(request.headers.get('host', ''))), token)


def _local_path(value):
    """Where to go after signing in: a path on this site only, never another address."""
    if value and value.startswith('/') and not value.startswith('//') and not re.search(r'[\\\s]', value):
        return value
    return '/'


def sign_in(request, token):
    from fastapi.responses import RedirectResponse

    if request.method not in ('GET', 'HEAD') or not _same(request.query_params.get('token', ''), token):
        return refusal(request.url.path, 'This link is not (or no longer) valid: the studio makes a new one each time it starts.')
    response = RedirectResponse(_local_path(request.query_params.get('next', '')), status_code=303)
    response.set_cookie(cookie_name(request.headers.get('host', '')), token, httponly=True, samesite='strict', path='/')
    return response


def refusal(path, why='This studio opens only with its link.'):
    from fastapi.responses import HTMLResponse, JSONResponse

    how = 'Run `tts-takes listen` again: it opens the running studio signed in (or use the link it printed).'
    if path.startswith('/api/'):
        return JSONResponse({'error': f'{why} {how}', 'tts_takes': True}, status_code=401)
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>tts-takes</title></head><body>'
        f'<h2>tts-takes Studio</h2><p>{why}</p>'
        '<p>Run <code>tts-takes listen</code> again: it opens the running studio signed in. With Docker, the link is in '
        '<code>docker compose logs studio</code>.</p></body></html>'
    )
    return HTMLResponse(page, status_code=401)
