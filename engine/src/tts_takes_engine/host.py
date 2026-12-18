"""The engine process: loads one engine's adapter and answers requests in JSON lines.

    python -m tts_takes_engine serve SOCKET CONFIG_JSON [--idle SECONDS] [--fd LISTENING_SOCKET_FD]
    python -m tts_takes_engine stdio CONFIG_JSON

CONFIG_JSON is {"adapter": "module:Class", "folder": "/the/engine/folder", "options": {...}, "spec": {...engine.toml...}}.
The folder (with engine.toml and the adapter's module) goes first on the import path; it may be null for an adapter that
is an installed package.

`serve` listens on a Unix socket, so every program working on narration (the page, Claude's MCP server, the terminal)
shares one process per engine and the model is loaded once. It exits after SECONDS without any connection (default
600; with 0 it exits as soon as the last connection closes). `stdio` answers on stdin and stdout instead, for one caller.

Protocol, one JSON object per line. A request:

    {"id": 1, "cmd": "describe" | "voices" | "load" | "phonemize" | "synth" | "stop", ...arguments}

    phonemize: {"text", "settings"}     synth: {"job": {text, settings, seed, phonemes, emphasis, mark, out, label}}

While answering, the engine may send events with the same id:

    {"id": 1, "event": "log", "message": "downloading kokoro-v1.0.onnx"}
    {"id": 1, "event": "ask", "question": "... Download?"}      -> the caller replies {"id": 1, "answer": true}
    {"id": 1, "event": "fetch", "repo": "owner/model"}          -> {"id": 1, "answer": "/its/folder"}
                                                                   or {"id": 1, "answer": null, "error": "why not"}

The engine process has no internet (see tts_takes/offline.py): a model it needs is downloaded by the caller ("fetch").

and then exactly one reply:

    {"id": 1, "ok": true, "result": {...}}
    {"id": 1, "ok": false, "kind": "exit" | "error", "error": "message"}

"exit" is a refusal with a message meant for the user (a missing model file you declined to download, a setting out of
range); "error" is anything else, with the end of the traceback. Requests are answered one at a time.
"""

import json
import os
import socket
import sys
import threading
import time
import traceback

import tts_takes_engine as te

from .audio import render


class Host:
    def __init__(self, config):
        self.config = config
        self.spec = config.get('spec') or {}
        if config.get('folder'):
            sys.path.insert(0, config['folder'])
        cls = te.load_class(config['adapter'])
        self.engine = cls(config.get('options') or {})
        self.engine.spec = self.spec
        caps = self.spec.get('capabilities', {})
        self.timed = bool(caps.get('timings', getattr(cls, 'timed', False)))
        self.loaded = None  # seconds the model took to load, once loaded
        self.lock = threading.Lock()
        self.started = time.time()
        self.served = 0

    def _load(self):
        if self.loaded is None:
            t0 = time.time()
            self.engine.load()
            self.loaded = time.time() - t0
            return True
        return False

    def answer(self, req):
        cmd = req.get('cmd')
        if cmd == 'describe':
            return {
                'protocol': te.PROTOCOL,
                'adapter': self.config['adapter'],
                'python': sys.executable,
                'pid': os.getpid(),
                'loaded': self.loaded is not None,
                'started': self.started,
                'served': self.served,
            }
        if cmd == 'voices':
            return {'voices': list(self.engine.list_voices())}
        if cmd == 'load':
            fresh = self._load()
            return {'fresh': fresh, 'seconds': self.loaded}
        if cmd == 'phonemize':
            self._load()
            return {'phonemes': self.engine.phonemize(req['text'], req.get('settings') or {})}
        if cmd == 'synth':
            self._load()
            return render(self.engine, req['job'], self.timed)
        raise SystemExit(f'unknown request "{cmd}"')

    def handle(self, rfile, send):
        """Answer the requests on one connection until it closes. Returns True if asked to stop."""
        for line in rfile:
            if not line.strip():
                continue
            req = json.loads(line)
            rid = req.get('id')
            if req.get('cmd') == 'stop':
                send({'id': rid, 'ok': True, 'result': {}})
                return True
            if 'answer' in req:  # an answer nobody is waiting for (the question was already given up on)
                continue

            def exchange(event, rid=rid):
                """Send an event and wait for the caller's reply to it: {'answer': ..., 'error': ...}."""
                send({'id': rid, **event})
                for reply in rfile:
                    if reply.strip():
                        r = json.loads(reply)
                        if r.get('id') == rid and 'answer' in r:
                            return r
                return {'answer': None, 'error': 'the caller went away'}

            def asker(question):
                return bool(exchange({'event': 'ask', 'question': question}).get('answer'))

            def fetcher(repo):
                r = exchange({'event': 'fetch', 'repo': str(repo)})
                if not isinstance(r.get('answer'), str):
                    raise SystemExit(r.get('error') or f'{repo} is not downloaded')
                return r['answer']

            with self.lock:
                te._asker, te._fetcher = asker, fetcher
                te._logger = lambda m, rid=rid: send({'id': rid, 'event': 'log', 'message': str(m)})
                try:
                    msg = {'id': rid, 'ok': True, 'result': self.answer(req)}
                except SystemExit as e:
                    msg = {'id': rid, 'ok': False, 'kind': 'exit', 'error': str(e.code if e.code is not None else '')}
                except BaseException as e:  # noqa: B036  (the caller should hear about anything, then we carry on)
                    traceback.print_exc()
                    tb = traceback.format_exception(type(e), e, e.__traceback__)
                    msg = {'id': rid, 'ok': False, 'kind': 'error', 'error': ''.join(tb[-3:]).strip()}
                    if isinstance(e, KeyboardInterrupt):
                        raise
                finally:
                    te._asker = te._logger = te._fetcher = None
                    self.served += 1
            send(msg)
        return False


def _sender(wfile):
    lock = threading.Lock()

    def send(msg):
        data = json.dumps(msg, ensure_ascii=False) + '\n'
        with lock:
            wfile.write(data)
            wfile.flush()

    return send


def serve(sock_path, host, idle=600.0, first_wait=60.0, fd=None):
    """Listen on a Unix socket until idle (see the module docstring). With `fd`, on the socket already listening there
    (made before the process lost the right to make sockets; see tts_takes/offline.py)."""
    if fd is not None:
        srv = socket.socket(fileno=fd)
    else:
        if os.path.exists(sock_path):
            os.unlink(sock_path)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)  # only this user may connect
        try:
            srv.bind(sock_path)
        finally:
            os.umask(old)
        srv.listen(16)
    srv.settimeout(0.5)
    state = {'active': 0, 'last': time.time(), 'stop': False, 'any': False}
    lock = threading.Lock()
    print(f'engine {host.config["adapter"]} ready on {sock_path} (pid {os.getpid()})', flush=True)

    def conn_thread(conn):
        try:
            with conn, conn.makefile('r', encoding='utf-8') as rf, conn.makefile('w', encoding='utf-8') as wf:
                if host.handle(rf, _sender(wf)):
                    state['stop'] = True
        except (BrokenPipeError, ConnectionResetError):
            pass  # the caller went away (closed the page, pressed Ctrl-C); the next request starts afresh
        finally:
            with lock:
                state['active'] -= 1
                state['last'] = time.time()

    try:
        while not state['stop']:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                with lock:
                    quiet = state['active'] == 0 and time.time() - state['last']
                    limit = idle if state['any'] else max(idle, first_wait)
                if quiet is not False and quiet >= limit:
                    print('no requests for a while, exiting', flush=True)
                    break
                continue
            with lock:
                state['active'] += 1
                state['any'] = True
            threading.Thread(target=conn_thread, args=(conn,), daemon=True).start()
    finally:
        srv.close()
        try:
            os.unlink(sock_path)
        except FileNotFoundError:
            pass


def stdio(config):
    """Answer requests on stdin/stdout. Whatever the engine's libraries print goes to stderr instead."""
    out = os.fdopen(os.dup(1), 'w', encoding='utf-8')
    os.dup2(2, 1)  # print() from libraries would corrupt the protocol; send it to stderr
    sys.stdout = sys.stderr
    Host(config).handle(sys.stdin, _sender(out))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) >= 3 and argv[0] == 'serve':
        idle = float(argv[argv.index('--idle') + 1]) if '--idle' in argv else 600.0
        fd = int(argv[argv.index('--fd') + 1]) if '--fd' in argv else None
        serve(argv[1], Host(json.loads(argv[2])), idle=idle, fd=fd)
    elif len(argv) >= 2 and argv[0] == 'stdio':
        stdio(json.loads(argv[1]))
    else:
        raise SystemExit(__doc__.split('\n\n')[1])
