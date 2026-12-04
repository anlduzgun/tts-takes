"""The local listening page: a small HTTP server on 127.0.0.1 that serves the page, the audio and a JSON API."""

import glob
import json
import mimetypes
import os
import re
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

from . import scriptfile
from .export import export
from .generate import ensure_measured, generate, list_voices, make_variant, phonemize
from .project import Project
from .specs import find, known

PAGE = resources.files('tts_takes').joinpath('page.html')


_voices = {}  # (engine, its options) -> voice names; asking the engine's environment takes a moment


def engines_info(project):
    out = {}
    for name in known():
        s = find(name)
        info = {
            'title': s.title,
            'settings': s.defaults,
            'controls': s.controls,
            'deterministic': s.deterministic,
            'timed': s.timed,
            'phonemes': s.phonemes,
        }
        if s.voices == 'list':
            key = (name, json.dumps(project.engine_opts.get(name, {}), sort_keys=True))
            if not _voices.get(key):  # an empty list is asked again: the files may have been downloaded since
                _voices[key] = list_voices(project, name)
            info['voices'] = _voices[key]
        out[name] = info
    return out


def ref_choices(project):
    """Reference clips on offer: ones made from Kokoro voices, and .wav files in the project folder or its refs/."""
    out = [''] + sorted('kokoro:' + os.path.basename(f)[:-4] for f in glob.glob(project.file('refs', '*@*.wav')))
    for pat in ('*.wav', os.path.join('refs', '*.wav')):
        out += sorted(os.path.relpath(f, project.root) for f in glob.glob(os.path.join(project.root, pat)))
    for t in project.takes.values():
        r = t['settings'].get('ref')
        if r and r not in out:
            out.append(r)
    return out


class State:
    def __init__(self, config_path):
        self.config_path = config_path
        self.jobs = []  # {'id', 'line', 'base', 'status', 'message', 'result'}
        self.lock = threading.Lock()

    def project(self):
        return Project(self.config_path)  # re-read, so edits to the script or config show on reload

    def snapshot(self):
        p = self.project()
        ensure_measured(p)
        return {
            'title': p.cfg.get('title') or os.path.basename(p.root),
            'target_lufs': p.target_lufs,
            'version': p.version(),
            'editable': scriptfile.editable(p),
            'script': os.path.relpath(p.script_path, p.root),
            'lines': p.lines,
            'takes': p.takes,
            'engines': engines_info(p),
            'refs': ref_choices(p),
            'files': p.store.takes(),
            'picks': p.store.picks(),
            'notes': p.store.notes(),
            'hidden': p.store.hidden(),
            'messages': p.store.messages(),
            'jobs': self.jobs[-30:],
        }

    def start(self, line, base, **kw):
        """A new take of one line from `base`, made in the background."""
        return self._run(line, base, lambda log: make_variant(self.project(), line, base, by='page', log=log, **kw))

    def start_line(self, line):
        """Every take of the config for one line (after its text changed, or for a new line), in the background."""
        return self._run(line, None, lambda log: generate(self.project(), [line], log=log))

    def _run(self, line, base, fn):
        job = {'id': len(self.jobs) + 1, 'line': line, 'base': base, 'status': 'queued', 'message': '', 'result': None}
        self.jobs.append(job)

        def work():
            job['status'] = 'running'
            try:
                job['result'] = fn(lambda m: job.__setitem__('message', m))
                job['status'] = 'done'
            except BaseException as e:  # SystemExit from a bad setting included
                job['status'] = 'failed'
                job['message'] = str(e)[-600:]
                traceback.print_exc()

        threading.Thread(target=work, daemon=True).start()
        return job


def handler(state):
    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def send(self, code, body, ctype='application/json'):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split('?')[0]
            try:
                if path == '/':
                    return self.send(200, PAGE.read_bytes(), 'text/html; charset=utf-8')
                if path == '/api/state':
                    return self.send(200, state.snapshot())
                if path == '/api/version':
                    running = any(j['status'] in ('queued', 'running') for j in state.jobs)
                    pr = state.project()
                    busy = pr.load('.busy.json', None)
                    return self.send(
                        200,
                        {
                            'version': pr.version(),
                            'running': running,
                            'busy': busy,
                            'jobs': [j for j in state.jobs if j['status'] in ('queued', 'running')],
                        },
                    )
                m = re.fullmatch(r'/audio/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.~-]+\.wav)', path)
                if m:
                    return self.audio(os.path.join(state.project().out, 'audio', m.group(1), m.group(2)))
            except SystemExit as e:
                return self.send(500, {'error': str(e)})
            self.send(404, {'error': 'not found'})

        def audio(self, f):
            if not os.path.isfile(f):
                return self.send(404, {'error': 'no such file'})
            size = os.path.getsize(f)
            start, end = 0, size - 1
            rng = re.fullmatch(r'bytes=(\d*)-(\d*)', self.headers.get('Range', '') or '')
            if rng:  # Safari only plays audio from servers that answer byte ranges
                a, b = rng.groups()
                if a:
                    start, end = int(a), int(b) if b else size - 1
                else:
                    start = size - int(b)
                end = min(end, size - 1)
            with open(f, 'rb') as fh:
                fh.seek(start)
                data = fh.read(end - start + 1)
            self.send_response(206 if rng else 200)
            self.send_header('Content-Type', mimetypes.guess_type(f)[0] or 'audio/wav')
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(len(data)))
            if rng:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            n = int(self.headers.get('Content-Length') or 0)
            try:
                body = json.loads(self.rfile.read(n) or b'{}')
            except ValueError:
                return self.send(400, {'error': 'bad json'})
            try:
                return self.post(self.path, body, state.project())
            except SystemExit as e:
                return self.send(400, {'error': str(e)})
            except Exception as e:
                traceback.print_exc()
                return self.send(500, {'error': str(e)})

        def post(self, path, body, p):
            if path == '/api/pick':
                p.store.pick(body['line'], body.get('variant') or None)
                return self.send(200, {'ok': True})
            if path == '/api/note':
                p.store.note(body['line'], body['variant'], body.get('note', ''))
                return self.send(200, {'ok': True})
            if path == '/api/hide':
                p.store.hide(body['line'], body['variant'], bool(body.get('hidden', True)))
                return self.send(200, {'ok': True})
            if path in ('/api/reroll', '/api/variant'):
                kw = {
                    k: body[k]
                    for k in ('settings', 'text', 'phonemes', 'emphasis', 'seed', 'engine', 'note')
                    if body.get(k) is not None
                }
                return self.send(200, state.start(body['line'], body.get('base') or body.get('variant'), **kw))
            if path == '/api/generate':
                p.line(body['line'])
                return self.send(200, state.start_line(body['line']))
            if path == '/api/script':
                kw = {k: body[k] for k in ('line', 'text', 'max', 'after', 'id', 'by') if k in body}
                return self.send(200, {'line': scriptfile.change(p, body.get('op'), **kw)})
            if path == '/api/phonemize':
                return self.send(200, {'phonemes': phonemize(p, body['engine'], body.get('settings') or {}, body['text'])})
            if path == '/api/message':
                mid = p.store.message('you', body.get('text'), body.get('line'), body.get('variant'))
                return self.send(200, {'id': mid})
            if path == '/api/message/done':
                p.store.set_done([int(body['id'])], bool(body.get('done', True)))
                return self.send(200, {'ok': True})
            if path == '/api/export':
                r = export(p, apply_gain=bool(body.get('apply_gain')), log=lambda m: None)
                r['dest'] = os.path.relpath(r['dest'], p.root)
                return self.send(200, r)
            self.send(404, {'error': 'not found'})

    return H


def serve(config_path, port=8765, host='127.0.0.1'):
    state = State(config_path)
    state.project()  # fail early on a bad config
    srv = ThreadingHTTPServer((host, port), handler(state))
    print(f'Listening page: http://{"localhost" if host == "127.0.0.1" else host}:{port}/   (Ctrl+C to stop)', flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
