"""Talking to engine processes (see tts_takes_engine/host.py for the other side and the protocol).

Windows uses a private stdio process per connection. On macOS and Linux each engine has a long-lived process
in its own Python environment, shared by the page, MCP server and terminal. The first request starts it; it loads its model once
and exits after TTS_TAKES_ENGINE_IDLE seconds without requests (default 180; 0 = right after each use, as before 0.4).

Processes are told apart by everything that changes what they do (the engine's Python, adapter, options, description
and the TTS_TAKES_* / HF_* environment), so two projects with different settings never share one by mistake. Their
sockets, logs and notes are in TTS_TAKES_RUN (default: a folder per user in the system's temporary folder).
"""

import contextlib
import hashlib
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

from . import __version__, offline
from .platform_io import exclusive_lock

USE_STDIO = os.name == 'nt'

_children = []  # engine processes started from here; reaped once they exit, so none lingers as a zombie
IDLE_DEFAULT = 180  # seconds without requests before an engine process exits and frees its model's memory
START_TIMEOUT = 120  # seconds for a new engine process to be listening (it imports only its adapter, not the model)


class EngineError(RuntimeError):
    """An engine failed (crashed, or raised something other than a message for the user)."""


def run_dir():
    explicit = os.environ.get('TTS_TAKES_RUN')
    default = 'tts-takes' if os.name == 'nt' else f'tts-takes-{os.getuid()}'
    d = explicit or os.path.join(tempfile.gettempdir(), default)
    os.makedirs(d, mode=0o700, exist_ok=True)
    if not explicit and os.name != 'nt':
        _check_private(d)
    return d


def _check_private(d):
    """The shared temporary folder (/tmp on Linux) is open to every user, and the default name is easy to guess: the
    folder for this user's sockets and logs must be one this user owns, not a link, and closed to others. Otherwise
    another user could have made it first, to put a socket of theirs (or a link to a file of yours) in its place."""
    st = os.lstat(d)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise SystemExit(
            f'{d} is not a folder of yours (another user may have made it): remove it, or set TTS_TAKES_RUN to a '
            'folder of your own'
        )
    if st.st_mode & 0o077:
        os.chmod(d, 0o700)


def idle_seconds():
    try:
        return float(os.environ.get('TTS_TAKES_ENGINE_IDLE', IDLE_DEFAULT))
    except ValueError:
        return float(IDLE_DEFAULT)


_LOCAL_ENGINES = {'chatterbox', 'piper', 'qwen3-tts', 'kokoro'}

# Environment variables that hold credentials, recognised by their names: whatever holds a key, token, secret, password
# or credentials, the cloud providers' own variables, and the SSH and GPG agents (which sign with your keys for anyone
# who reaches them). Hugging Face's token too: tts-takes downloads models itself (models.py), engines never do.
_SECRET_NAME = re.compile(r'API_?KEY|(^|_)KEYS?$|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|PRIVATE_?KEY|AUTH')
_SECRET_PREFIXES = ('AWS_', 'AZURE_', 'GOOGLE_', 'GCLOUD_', 'GCP_', 'OPENAI_', 'ANTHROPIC_', 'ELEVENLABS_', 'GEMINI_')
_SECRET_NAMES = {'SSH_AUTH_SOCK', 'GPG_AGENT_INFO', 'DATABASE_URL', 'KUBECONFIG', 'NETRC', 'DOCKER_CONFIG'}
# What installing packages may need, kept for installs only: a private index's login, git+ssh through the SSH agent.
_FOR_INSTALLS = ('UV_', 'PIP_', 'GIT_', 'SSH_AUTH_SOCK')


def _is_secret(name):
    n = name.upper()
    return n in _SECRET_NAMES or n.startswith(_SECRET_PREFIXES) or bool(_SECRET_NAME.search(n))


def local_env():
    """This environment without credentials (see _is_secret), for installing engines. Proxies, devices and the
    settings and logins of package installs stay."""
    env = {k: v for k, v in os.environ.items() if not _is_secret(k) or k.upper().startswith(_FOR_INSTALLS)}
    env['PYTHONSAFEPATH'] = '1'  # Python looks for modules only where it was installed (see _worker_env)
    return env


def _worker_env(name, spec=None):
    """An engine process's environment: no credentials, but for the ones its engine.toml asks for by name (`[auth]
    env_vars`, a cloud engine's API key). An engine of your own that reads a key from the environment declares it
    there. Libraries are told there is no internet, as there is none in the box (offline.py)."""
    declared = {v.upper() for v in ((spec.auth.get('env_vars') if spec is not None else None) or [])}
    env = {k: v for k, v in os.environ.items() if k.upper() in declared or not _is_secret(k)}
    env['TTS_TAKES_MODELS_DIR'] = _models_root()
    # Python would otherwise look first in the folder it starts in (for `-m` and `-c`): in a project folder someone
    # sent you, a numpy.py there would be run instead of numpy. Engines also start in the private run folder.
    env['PYTHONSAFEPATH'] = '1'
    return offline.env(env) if offline.wanted(spec) else env


def run_in_engine(python, args, spec=None, **kw):
    """Run `python *args` in an engine's environment (a check) as its engine runs: in the box without internet
    (offline.py), without credentials, in the private run folder. Returns the CompletedProcess, output as text."""
    name = getattr(spec, 'name', '')
    return subprocess.run(
        offline.command([python, *args], spec),
        env=_worker_env(name, spec),
        cwd=run_dir(),
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        **kw,
    )


def _config(spec, options):
    opts = {k: v for k, v in (options or {}).items() if k != 'python'}
    if spec.name in _LOCAL_ENGINES:
        opts.pop('api_key', None)
    return {'adapter': spec.adapter, 'folder': spec.folder, 'options': opts, 'spec': spec.data}


def _models_root():
    """The central model store engine processes are told about (TTS_TAKES_MODELS_DIR, the Settings preference, or
    the default under the home folder)."""
    from .specs import models_root  # imported here, so this module stays light for whoever imports it

    return models_root()


def _key(python, config):
    env = {k: v for k, v in os.environ.items() if k.startswith(('TTS_TAKES_', 'HF_')) and k not in ('TTS_TAKES_YES',)}
    # the models folder may come from the preferences rather than the environment: a changed one is a new process
    blob = json.dumps([__version__, 'env-v2', python, config, env, _models_root()], sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def _reap():
    _children[:] = [p for p in _children if p.poll() is None]


def _alive(pid):
    _reap()
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError, TypeError):
        return False


def _tail(path, n=20):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return '\n'.join(f.read().splitlines()[-n:])
    except FileNotFoundError:
        return ''


class Connection:
    def __init__(self, sock_path, log_path, name, fetch=None):
        self.name, self.log_path, self.fetch = name, log_path, fetch
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(sock_path)
        self.r = self.sock.makefile('r', encoding='utf-8')
        self.w = self.sock.makefile('w', encoding='utf-8')
        self.n = 0

    def close(self):
        for f in (self.r, self.w, self.sock):
            with contextlib.suppress(OSError):
                f.close()

    def _send(self, msg):
        self.w.write(json.dumps(msg, ensure_ascii=False) + '\n')
        self.w.flush()

    def request(self, cmd, on_log=None, on_ask=None, **args):
        """Send one request and wait for its reply. Raises SystemExit for a message meant for the user, EngineError
        for a failure, ConnectionError if the process went away before answering anything."""
        self.n += 1
        rid = self.n
        self._send({'id': rid, 'cmd': cmd, **args})
        heard = False
        for line in self.r:
            if not line.strip():
                continue
            msg = json.loads(line)
            if msg.get('id') != rid:
                continue
            heard = True
            if msg.get('event') == 'log':
                (on_log or (lambda m: None))(msg['message'])
            elif msg.get('event') == 'ask':
                self._send({'id': rid, 'answer': bool(on_ask(msg['question']) if on_ask else False)})
            elif msg.get('event') == 'fetch':  # the engine has no internet: tts-takes downloads the model it needs
                self._send({'id': rid, **self._fetch(str(msg.get('repo')), on_ask, on_log)})
            elif 'ok' in msg:
                if msg['ok']:
                    return msg['result']
                if msg.get('kind') == 'exit':
                    raise SystemExit(msg['error'])
                raise EngineError(f'{self.name} failed: {msg["error"]}')
        raise (EngineError if heard else ConnectionError)(
            f'{self.name}: the engine process stopped while answering'
            + (f'; the end of its log ({self.log_path}):\n{_tail(self.log_path)}' if _tail(self.log_path) else '')
        )

    def _fetch(self, repo, on_ask, on_log):
        """Download a model an engine asked for (models.fetch_for_engine); the reply to its 'fetch' event."""
        if self.fetch is None:
            return {'answer': None, 'error': f'{self.name}: {repo} is not downloaded, and nothing downloads it here'}
        try:
            return {'answer': self.fetch(repo, on_ask or (lambda q: False), on_log or (lambda m: None))}
        except SystemExit as e:
            return {'answer': None, 'error': str(e.code)}
        except Exception as e:  # a download that failed: the engine reports it as its own refusal
            return {'answer': None, 'error': f'{repo}: download failed ({type(e).__name__}: {e})'}


class StdioConnection(Connection):
    """One private process for a batch on platforms without Unix sockets."""

    def __init__(self, python, config, log_path, name, spec=None, fetch=None):
        self.name, self.log_path, self.n, self.fetch = name, log_path, 0, fetch
        with open(log_path, 'w') as log:
            self.proc = subprocess.Popen(
                offline.command([python, '-m', 'tts_takes_engine', 'stdio', json.dumps(config, default=str)], spec),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                encoding='utf-8',
                env={**_worker_env(name, spec), 'PYTHONIOENCODING': 'utf-8'},
                cwd=os.path.dirname(log_path),  # the private run folder, never the project's (see _worker_env)
            )
        self.r, self.w = self.proc.stdout, self.proc.stdin

    def close(self):
        # EOF ends the host loop even when an adapter refused a request.
        with contextlib.suppress(OSError):
            self.w.close()
        self.r.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


class Engine:
    """One engine process, started if it is not running. Use connect() for a connection to it."""

    def __init__(self, name, spec, python, options=None):
        self.name, self.spec, self.python, self.options = name, spec, python, dict(options or {})
        self.config = _config(spec, options)
        base = f'{"".join(c if c.isalnum() else "-" for c in name)[:40]}-{_key(python, self.config)}'
        d = run_dir()
        self.sock_path, self.log_path, self.info_path = (os.path.join(d, base + x) for x in ('.sock', '.log', '.json'))
        self.lock_path = os.path.join(d, base + '.lock')
        if not USE_STDIO and len(os.fsencode(self.sock_path)) > 100:
            raise SystemExit(f'the folder for engine sockets is too deep ({d}); set TTS_TAKES_RUN to a short path')

    def _fetch(self, repo, ask, log):
        from .models import fetch_for_engine

        return fetch_for_engine(self.spec, repo, ask, log, self.options)

    def _try(self):
        try:
            return Connection(self.sock_path, self.log_path, self.name, self._fetch)
        except (FileNotFoundError, ConnectionRefusedError):
            return None

    def _spawn(self):
        with open(self.log_path, 'w') as log:
            cmd = [self.python, '-m', 'tts_takes_engine', 'serve', self.sock_path, json.dumps(self.config, default=str)]
            proc = subprocess.Popen(
                offline.command([*cmd, '--idle', str(idle_seconds())], self.spec),  # no internet: see offline.py
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # outlives this command, so the next one finds the model loaded
                env=_worker_env(self.name, self.spec),
                cwd=os.path.dirname(self.sock_path),  # the private run folder, never the project's (see _worker_env)
            )
        _reap()
        _children.append(proc)
        with open(self.info_path, 'w') as f:
            json.dump({'engine': self.name, 'pid': proc.pid, 'python': self.python, 'started': time.time()}, f)
        t0 = time.time()
        while time.time() - t0 < START_TIMEOUT:
            c = self._try()
            if c:
                return c
            if proc.poll() is not None:
                raise EngineError(f'{self.name}: the engine process did not start:\n{_tail(self.log_path)}')
            time.sleep(0.05)
        proc.kill()
        raise EngineError(f'{self.name}: the engine process did not start within {START_TIMEOUT} s:\n{_tail(self.log_path)}')

    def connect(self):
        if USE_STDIO:
            return StdioConnection(self.python, self.config, self.log_path, self.name, self.spec, self._fetch)
        c = self._try()
        if c:
            return c
        with exclusive_lock(self.lock_path):  # two programs starting the same engine at once start it once
            return self._try() or self._spawn()

    def call(self, cmd, on_log=None, on_ask=None, conn=None, **args):
        """One request; starts the process if needed, and once more if it went away just before (idle exit, crash)."""
        for attempt in (0, 1):
            c = conn or self.connect()
            try:
                return c.request(cmd, on_log=on_log, on_ask=on_ask, **args)
            except ConnectionError:
                if attempt or conn:
                    raise
            finally:
                if conn is None:
                    c.close()


def _rss_mb(pids):
    """{pid: resident memory in MB} from one `ps` call; empty where `ps` is missing or not allowed (a sandbox)."""
    if not pids:
        return {}
    try:
        r = subprocess.run(
            ['ps', '-o', 'pid=,rss=', '-p', ','.join(str(p) for p in pids)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    out = {}
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            out[int(parts[0])] = round(int(parts[1]) / 1024, 1)  # ps reports kilobytes
    return out


def running(rss=True):
    """[{engine, pid, python, started, sock, rss_mb}] for engine processes that are running now. `rss_mb` is the
    memory a process holds right now (None if it cannot be read, or with rss=False, which skips the `ps` call)."""
    if USE_STDIO:
        return []  # no shared engine daemon to discover or signal
    out = []
    d = run_dir()
    for f in sorted(os.listdir(d)):
        if not f.endswith('.json'):
            continue
        try:
            info = json.load(open(os.path.join(d, f)))
        except (OSError, ValueError):
            continue
        sock = os.path.join(d, f[: -len('.json')] + '.sock')
        if _alive(info.get('pid')) and os.path.exists(sock):
            out.append({**info, 'sock': sock})
        else:
            for x in ('.json', '.sock', '.lock'):
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(d, f[: -len('.json')] + x))
    mem = _rss_mb([p['pid'] for p in out]) if rss else {}
    for p in out:
        p['rss_mb'] = mem.get(p['pid'])
    return out


def stop(name=None, wait=10.0):
    """Stop running engine processes (all, or those of one engine), freeing their memory. Returns how many."""
    n = 0
    for info in running(rss=False):
        if name and info['engine'] != name:
            continue
        try:
            c = Connection(info['sock'], '', info['engine'])
            c.sock.settimeout(wait)
            c.request('stop')
            c.close()
        except (OSError, ValueError, ConnectionError, EngineError):
            with contextlib.suppress(OSError):
                os.kill(info['pid'], signal.SIGTERM)
        t0 = time.time()
        while _alive(info['pid']) and time.time() - t0 < wait:
            time.sleep(0.05)
        if _alive(info['pid']):
            with contextlib.suppress(OSError):
                os.kill(info['pid'], signal.SIGKILL)
        n += 1
    running(rss=False)  # tidy up
    return n


def terminal_asker(log):
    """How a download question is answered: TTS_TAKES_YES=1 says yes; in a terminal you are asked; otherwise no."""

    def ask(question):
        if os.environ.get('TTS_TAKES_YES') == '1':
            return True
        if log is print and sys.stdin and sys.stdin.isatty():
            return input(question + ' [y/N] ').strip().lower() in ('y', 'yes')
        log(question + '\nNot a terminal, so not downloading. Run again in a terminal, or with --yes.')
        return False

    return ask
