"""The local listening page: a small HTTP server on 127.0.0.1 that serves the page, the audio and a JSON API."""
import json
import mimetypes
import os
import re
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

from .engines import engine_class
from .export import export
from .generate import reroll
from .project import Project

PAGE = resources.files('tts_takes').joinpath('page.html')


class State:
    def __init__(self, config_path):
        self.config_path = config_path
        self.lock = threading.Lock()
        self.jobs = []          # {'line', 'variant', 'status', 'message'}
        self.queue_lock = threading.Lock()   # one generation at a time

    def project(self):
        return Project(self.config_path)  # re-read, so edits to the script or config show on reload

    def snapshot(self):
        p = self.project()
        takes = p.load('takes.json', {})
        return {'title': p.cfg.get('title') or os.path.basename(p.root), 'target_lufs': p.target_lufs,
                'lines': p.lines, 'takes': {k: {'engine': v['engine'], 'settings': {s: (os.path.basename(x) if s == 'ref' and x else x)
                                                                                     for s, x in v['settings'].items()},
                                                 'seed': v['seed'], 'note': v['note']} for k, v in p.takes.items()},
                'deterministic': {k: engine_class(v['engine']).deterministic for k, v in p.takes.items()},
                'files': takes, 'picks': p.load('picks.json', {}), 'notes': p.load('notes.json', {}), 'jobs': self.jobs[-20:]}

    def reroll(self, line, variant):
        job = {'line': line, 'variant': variant, 'status': 'queued', 'message': ''}
        self.jobs.append(job)

        def work():
            with self.queue_lock:
                job['status'] = 'running'
                try:
                    job['result'] = reroll(self.project(), line, variant, log=lambda m: job.__setitem__('message', m))
                    job['status'] = 'done'
                except BaseException as e:  # SystemExit from a config problem included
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
            if path == '/':
                return self.send(200, PAGE.read_bytes(), 'text/html; charset=utf-8')
            if path == '/api/state':
                return self.send(200, state.snapshot())
            m = re.fullmatch(r'/audio/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.~-]+\.wav)', path)
            if m:
                return self.audio(os.path.join(state.project().out, 'audio', m.group(1), m.group(2)))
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
            p = state.project()
            path = self.path
            with state.lock:
                if path == '/api/pick':
                    picks = p.load('picks.json', {})
                    if body.get('variant'):
                        picks[body['line']] = body['variant']
                    else:
                        picks.pop(body['line'], None)
                    p.save('picks.json', picks)
                    return self.send(200, {'ok': True})
                if path == '/api/note':
                    notes = p.load('notes.json', {})
                    key = f'{body["line"]}/{body["variant"]}'
                    if body.get('note', '').strip():
                        notes[key] = body['note'].strip()
                    else:
                        notes.pop(key, None)
                    p.save('notes.json', notes)
                    return self.send(200, {'ok': True})
            if path == '/api/reroll':
                return self.send(200, state.reroll(body['line'], body['variant']))
            if path == '/api/export':
                try:
                    r = export(p, apply_gain=bool(body.get('apply_gain')), log=lambda m: None)
                    r['dest'] = os.path.relpath(r['dest'], p.root)
                    return self.send(200, r)
                except Exception as e:
                    return self.send(500, {'error': str(e)})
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
