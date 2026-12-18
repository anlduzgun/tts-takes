import hashlib
import http.server
import json
import threading
import time
import urllib.parse

import pytest


@pytest.fixture(autouse=True)
def _studio_globals(monkeypatch):
    """TestClient sends `Host: testserver`. The studio answers only names that always mean this computer, so the
    tests add that one; outside the tests it is a name a network's DNS could point anywhere (see api/app.py). They
    also come in without the studio's link (api/access.py), which test_api_v2 checks on its own.
    create_app() turns on specs.configured_classes_only for the process: back to off after every test.
    No test reaches Hugging Face (HF_ENDPOINT points at a closed port unless a test starts `fake_hf_hub`) or a package
    index (uv is offline: an install a test did not fake fails at once instead of downloading)."""
    from tts_takes import specs
    from tts_takes.api import access
    from tts_takes.api import app as studio

    monkeypatch.setattr(studio, 'LOCAL_HOSTS', studio.LOCAL_HOSTS | {'testserver'})
    monkeypatch.setattr(access, 'REQUIRED', False)  # the tests' clients come in without the link; see test_api_v2
    monkeypatch.setattr(specs, 'configured_classes_only', False)
    monkeypatch.setenv('HF_ENDPOINT', 'http://127.0.0.1:9')
    monkeypatch.setenv('UV_OFFLINE', '1')
    for name in ('HF_TOKEN', 'HUGGING_FACE_HUB_TOKEN'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('HF_TOKEN_PATH', '/nonexistent/hf-token')


class FakeHub:
    """A stand-in for Hugging Face: `add(repo, revision, {path: bytes})`, then the API listing
    (/api/models/<repo>/revision/<commit>?blobs=true, with SHA-256 for files over 1 KB as for Hugging Face's large
    files, the git object hash for the others) and the files (/<repo>/resolve/<commit>/<path>; large ones redirect to
    /cdn, as Hugging Face's go to its storage). `served` lists the paths asked for and `auth` each request's
    Authorization header; `slow` (seconds per 64 KB) makes downloads take a while; `tamper[path] = bytes` serves other
    bytes than the listing's hash says; `answer_sha` makes the listing claim another commit."""

    def __init__(self):
        self.repos, self.served, self.slow, self.tamper, self.auth, self.answer_sha = {}, [], 0.0, {}, [], None

    def add(self, repo, revision, files):
        self.repos[(repo, revision)] = dict(files)

    def listing(self, repo, revision):
        siblings = []
        for path, data in self.repos[(repo, revision)].items():
            entry = {'rfilename': path, 'size': len(data)}
            entry['blobId'] = hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()
            if len(data) > 1024:
                entry['lfs'] = {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data), 'pointerSize': 130}
            siblings.append(entry)
        return {'id': repo, 'sha': self.answer_sha or revision, 'siblings': siblings}


@pytest.fixture
def fake_hf_hub(monkeypatch):
    hub = FakeHub()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            url = urllib.parse.urlsplit(self.path)
            parts = [urllib.parse.unquote(p) for p in url.path.strip('/').split('/')]
            hub.served.append(url.path)
            hub.auth.append(self.headers.get('Authorization'))
            if parts[:2] == ['api', 'models'] and 'revision' in parts:
                i = parts.index('revision')
                key = ('/'.join(parts[2:i]), parts[i + 1])
                if key not in hub.repos:
                    return self.send_error(404)
                body = json.dumps(hub.listing(*key)).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            if 'resolve' in parts or parts == ['cdn']:
                if parts == ['cdn']:
                    q = urllib.parse.parse_qs(url.query)
                    key, path = (q['repo'][0], q['rev'][0]), q['path'][0]
                else:
                    i = parts.index('resolve')
                    key, path = ('/'.join(parts[:i]), parts[i + 1]), '/'.join(parts[i + 2 :])
                files = hub.repos.get(key, {})
                if path not in files:
                    return self.send_error(404)
                if parts != ['cdn'] and len(files[path]) > 1024:  # large files come from Hugging Face's storage
                    self.send_response(302)
                    query = urllib.parse.urlencode({'repo': key[0], 'rev': key[1], 'path': path})
                    self.send_header('Location', f'/cdn?{query}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return None
                data = hub.tamper.get(path, files[path])
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                try:
                    for at in range(0, len(data), 65536):
                        self.wfile.write(data[at : at + 65536])
                        if hub.slow:
                            time.sleep(hub.slow)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return None
            return self.send_error(404)

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv('HF_ENDPOINT', f'http://127.0.0.1:{server.server_address[1]}')
    yield hub
    server.shutdown()
    server.server_close()
