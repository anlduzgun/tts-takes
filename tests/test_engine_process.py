"""The long-lived engine process (tts_takes_engine.host) and the client side (tts_takes.engine_client), with a small
fake engine so no speech model is needed."""

import copy
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import types

import pytest
import soundfile as sf

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
ENGINE_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'engine', 'src'))
sys.path.insert(0, SRC)
from tts_takes import engine_client  # noqa: E402
from tts_takes.specs import find  # noqa: E402

FAKE = '''
import os, sys
import numpy as np
from tts_takes_engine import Engine, ask, log

class Fake(Engine):
    """A fake engine: a 440 Hz tone, one second per word."""
    settings = {'gain': 0.5}
    controls = {'gain': {'kind': 'range', 'min': 0, 'max': 1}}
    timed = False

    def load(self):
        if os.environ.get('FAKE_NEEDS_DOWNLOAD') and not ask('Fake needs a file. Download?'):
            raise SystemExit('Fake: nothing downloaded.')
        log('fake model loaded')
        self.loads = getattr(self, 'loads', 0) + 1

    def synth(self, text, settings, seed, phonemes=None):
        if text == 'crash':
            os._exit(3)
        if text == 'boom':
            raise ValueError('boom')
        sr = 8000
        n = sr * len(text.split())
        t = np.arange(n) / sr
        return (float(settings['gain']) * np.sin(2 * np.pi * 440 * t)).astype(np.float32), sr

    def phonemize(self, text, settings):
        return text.upper()

    def list_voices(self):
        # what this process has imported: the engine side must not need tts_takes itself
        return sorted(m for m in sys.modules if m == 'tts_takes' or m.startswith('tts_takes.'))
'''


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / 'fake_engine.py').write_text(textwrap.dedent(FAKE))
    run = tempfile.mkdtemp(prefix='ttst-', dir='/tmp' if os.path.isdir('/tmp') else None)  # socket paths must be short
    monkeypatch.setenv('TTS_TAKES_RUN', run)
    monkeypatch.setenv('TTS_TAKES_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join([str(tmp_path), SRC, ENGINE_SRC]))
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delenv('TTS_TAKES_YES', raising=False)
    monkeypatch.delenv('FAKE_NEEDS_DOWNLOAD', raising=False)
    yield tmp_path
    engine_client.stop()
    shutil.rmtree(run, ignore_errors=True)


def fake():
    return engine_client.Engine('fake_engine:Fake', find('fake_engine:Fake'), sys.executable)


def job(tmp, text='one two', **kw):
    return {'text': text, 'settings': {'gain': 0.5}, 'seed': 1, 'out': str(tmp / 'out' / 'a.wav'), 'label': 'a', **kw}


@pytest.mark.skipif(os.name == 'nt', reason='Shared Unix engine daemon')
def test_synth_writes_the_file_and_the_model_stays_loaded(env):
    e = fake()
    logs = []
    r = e.call('load', on_log=logs.append)
    assert r['fresh'] and logs == ['fake model loaded']
    r = e.call('synth', job=job(env))
    x, sr = sf.read(env / 'out' / 'a.wav')
    assert sr == 8000 and 1.8 < len(x) / sr <= 2.0 and abs(r['duration'] - len(x) / sr) < 1e-6
    assert not (env / 'out' / 'a.wav.part.wav').exists()
    # a second client (say, Claude's MCP server) finds the same process with the model still loaded
    pid = e.call('describe')['pid']
    assert fake().call('describe')['pid'] == pid
    assert fake().call('load')['fresh'] is False
    assert [p['pid'] for p in engine_client.running()] == [pid]


def test_engine_side_does_not_import_tts_takes(env):
    assert fake().call('voices')['voices'] == []


def test_phonemize_and_emphasis_without_timings(env):
    e = fake()
    assert e.call('phonemize', text='abc', settings={}) == {'phonemes': 'ABC'}
    r = e.call('synth', job=job(env, emphasis={'gain_db': 3}, mark='two'))
    assert 'no word timings' in r['note']


def test_messages_and_failures(env):
    e = fake()
    with pytest.raises(SystemExit, match='unknown request'):
        e.call('dance')
    with pytest.raises(engine_client.EngineError, match='boom'):
        e.call('synth', job=job(env, text='boom'))
    pid = e.call('describe')['pid']  # still running after both
    with pytest.raises(engine_client.EngineError, match='stopped while answering'):
        e.call('synth', job=job(env, text='crash'))
    assert e.call('describe')['pid'] != pid  # started again on the next request


def test_download_question_goes_to_the_caller(env, monkeypatch):
    monkeypatch.setenv('FAKE_NEEDS_DOWNLOAD', '1')  # inherited by the process the first call starts
    asked = []
    with pytest.raises(SystemExit, match='nothing downloaded'):
        fake().call('load', on_ask=lambda q: asked.append(q) or False)
    assert asked == ['Fake needs a file. Download?']
    assert fake().call('load', on_ask=lambda q: True)['fresh']


@pytest.mark.skipif(os.name == 'nt', reason='Shared Unix engine daemon')
def test_idle_exit_and_stop(env, monkeypatch):
    monkeypatch.setenv('TTS_TAKES_ENGINE_IDLE', '0')
    e = fake()
    pid = e.call('describe')['pid']
    t0 = time.time()
    while engine_client._alive(pid) and time.time() - t0 < 10:
        engine_client.running()  # reaps it
        time.sleep(0.1)
    assert not engine_client._alive(pid)
    monkeypatch.setenv('TTS_TAKES_ENGINE_IDLE', '600')
    fake().call('describe')
    assert engine_client.stop() == 1 and engine_client.running() == []


def test_stdio_mode(env):
    import json

    cfg = json.dumps({'adapter': 'fake_engine:Fake', 'options': {}, 'spec': {}})
    p = subprocess.run(
        [sys.executable, '-m', 'tts_takes_engine', 'stdio', cfg],
        input='{"id": 1, "cmd": "phonemize", "text": "hi", "settings": {}}\n{"id": 2, "cmd": "stop"}\n',
        capture_output=True,
        text=True,
        env=os.environ,
        timeout=60,
    )
    lines = [json.loads(x) for x in p.stdout.splitlines()]  # every stdout line is protocol
    assert lines == [
        {'id': 1, 'event': 'log', 'message': 'fake model loaded'},
        {'id': 1, 'ok': True, 'result': {'phonemes': 'HI'}},
        {'id': 2, 'ok': True, 'result': {}},
    ]


def test_private_stdio_batch(env, monkeypatch):
    """Exercise the Windows transport on every OS, including Unicode, session reuse and process cleanup."""
    monkeypatch.setattr(engine_client, 'USE_STDIO', True)
    monkeypatch.setenv('TTS_TAKES_RUN', str(env / ('long-path-' * 8)))
    monkeypatch.setenv('PYTHONIOENCODING', 'ascii')
    e = fake()
    c = e.connect()
    try:
        assert c.request('load')['fresh']
        assert not c.request('load')['fresh']
        assert c.request('phonemize', text='café 音声', settings={})['phonemes'] == 'CAFÉ 音声'
        result = e.call('synth', conn=c, job=job(env, out=str(env / 'ünlü ses.wav')))
        assert result['duration'] > 0 and sf.info(env / 'ünlü ses.wav').samplerate == 8000
        assert engine_client.running() == []
    finally:
        c.close()
    assert c.proc.returncode == 0


@pytest.mark.skipif(os.name == 'nt', reason='Windows has no engine sockets and no shared /tmp')
def test_socket_folder_in_the_shared_temp_folder_must_be_yours(tmp_path, monkeypatch):
    monkeypatch.delenv('TTS_TAKES_RUN', raising=False)
    monkeypatch.setattr(tempfile, 'gettempdir', lambda: str(tmp_path))
    d = tmp_path / f'tts-takes-{os.getuid()}'
    assert engine_client.run_dir() == str(d) and (d.stat().st_mode & 0o777) == 0o700
    d.chmod(0o755)  # made open by hand (or by an older version): closed again
    engine_client.run_dir()
    assert (d.stat().st_mode & 0o777) == 0o700

    # made first by someone else, or a link to somewhere else: refused, never used
    other = tmp_path / 'elsewhere'
    other.mkdir()
    shutil.rmtree(d)
    d.symlink_to(other)
    with pytest.raises(SystemExit, match='not a folder of yours'):
        engine_client.run_dir()
    real_uid = os.getuid()
    monkeypatch.setattr(os, 'getuid', lambda: real_uid + 1)
    (tmp_path / f'tts-takes-{real_uid + 1}').mkdir(mode=0o700)  # owned by the real user, not by "this" one
    with pytest.raises(SystemExit, match='not a folder of yours'):
        engine_client.run_dir()


@pytest.mark.parametrize('stdio', [True, pytest.param(False, marks=pytest.mark.skipif(os.name == 'nt', reason='Unix socket'))])
def test_local_worker_does_not_inherit_provider_keys(env, monkeypatch, stdio):
    monkeypatch.setattr(engine_client, 'USE_STDIO', stdio)
    monkeypatch.setenv('GEMINI_API_KEY', 'fake-gemini')
    monkeypatch.setenv('OPENAI_API_KEY', 'fake-openai')
    monkeypatch.setenv('HF_TOKEN', 'fake-hf')
    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', str(env / 'weights'))
    path = env / 'fake_engine.py'
    path.write_text(
        FAKE.replace(
            "        log('fake model loaded')",
            """        assert 'api_key' not in self.options
        assert 'GEMINI_API_KEY' not in os.environ and 'OPENAI_API_KEY' not in os.environ
        assert 'HF_TOKEN' not in os.environ and os.environ['HF_HUB_OFFLINE'] == '1'  # tts-takes downloads, not engines
        assert os.environ['TTS_TAKES_MODELS_DIR'].endswith('weights')""",
        )
    )
    spec = find('chatterbox')
    spec.adapter = 'fake_engine:Fake'
    spec.folder = str(env)
    worker = engine_client.Engine('chatterbox', spec, sys.executable, {'api_key': 'unused'})
    assert worker.call('load')['fresh']
    assert engine_client._worker_env('gemini-tts', find('gemini-tts'))['GEMINI_API_KEY'] == 'fake-gemini'
    third = types.SimpleNamespace(auth={'env_vars': ['OPENAI_API_KEY']})  # an engine of yours asks for its key
    assert engine_client._worker_env('third-party', third)['OPENAI_API_KEY'] == 'fake-openai'
    assert 'OPENAI_API_KEY' not in engine_client._worker_env('third-party')  # one that does not ask gets none


def test_engine_processes_get_no_credentials_they_did_not_ask_for(monkeypatch):
    """Credentials are recognised by name, not from a fixed list: a key, token, secret or password of any service,
    the cloud providers' variables and the SSH agent. Installs keep what installing may need."""
    secrets = {
        'AWS_SECRET_ACCESS_KEY': 'x', 'AWS_PROFILE': 'x', 'AZURE_CLIENT_SECRET': 'x', 'GOOGLE_APPLICATION_CREDENTIALS': 'x',
        'GITHUB_TOKEN': 'x', 'NPM_TOKEN': 'x', 'DEEPGRAM_API_KEY': 'x', 'STRIPE_KEY': 'x', 'MY_SERVICE_PASSWORD': 'x',
        'SSH_AUTH_SOCK': 'x', 'UV_INDEX_CORP_PASSWORD': 'x', 'GEMINI_API_KEY': 'x', 'ElevenLabs_Api_Key': 'x',
        'HF_TOKEN': 'x', 'HUGGING_FACE_HUB_TOKEN': 'x',
    }  # fmt: skip
    plain = {'HTTPS_PROXY': 'x', 'CUDA_VISIBLE_DEVICES': '0', 'UV_INDEX_URL': 'x', 'LANG': 'x'}
    for k, v in {**secrets, **plain}.items():
        monkeypatch.setenv(k, v)
    worker = engine_client._worker_env('kokoro', find('kokoro'))
    assert not {k for k in worker if k in secrets} and all(worker[k] == v for k, v in plain.items())
    gemini = engine_client._worker_env('gemini-tts', find('gemini-tts'))
    assert gemini['GEMINI_API_KEY'] == 'x' and 'AWS_SECRET_ACCESS_KEY' not in gemini  # only what it declares
    install = engine_client.local_env()
    assert install['UV_INDEX_CORP_PASSWORD'] == 'x' and install['SSH_AUTH_SOCK'] == 'x'  # a private index, git+ssh
    assert not {k for k in install if k in secrets and not k.startswith(('UV_', 'SSH_'))}


@pytest.mark.parametrize('stdio', [True, pytest.param(False, marks=pytest.mark.skipif(os.name == 'nt', reason='Unix socket'))])
def test_nothing_is_imported_from_the_folder_you_start_in(env, tmp_path, monkeypatch, stdio):
    """`cd downloaded-project && tts-takes generate`: Python would look for modules in that folder first, so a numpy.py
    or json.py the project brought would run instead of the real one. Engines, the checks run in their Python, and
    `python -m tts_takes` never look there."""
    monkeypatch.setattr(engine_client, 'USE_STDIO', stdio)
    proj = tmp_path / 'downloaded-project'
    proj.mkdir()
    marker = tmp_path / 'project-code-ran'
    for module in ('numpy', 'json', 'soundfile', 'argparse'):
        (proj / f'{module}.py').write_text(f'open({str(marker)!r}, "a").write("{module} ")\nraise SystemExit("planted")\n')
    monkeypatch.chdir(proj)

    spec = find('chatterbox')
    spec.adapter, spec.folder = 'fake_engine:Fake', str(env)
    worker = engine_client.Engine('chatterbox', spec, sys.executable)
    assert worker.call('load')['fresh']  # imports numpy and soundfile: the real ones
    r = subprocess.run([sys.executable, '-c', 'import json, numpy'], env=engine_client.local_env(), cwd=engine_client.run_dir())
    assert r.returncode == 0
    cli = subprocess.run([sys.executable, '-m', 'tts_takes', '--help'], capture_output=True, text=True)
    assert cli.returncode == 0 and 'usage' in cli.stdout
    assert not marker.exists(), marker.read_text()


NET_PROBE = '''
import json, os, socket
from tts_takes_engine import Engine, fetch, log

class Probe(Engine):
    """Tries the network while loading and writes what happened to PROBE_OUT."""
    settings = {}

    def load(self):
        seen = {}
        def attempt(name, f):
            try:
                f()
                seen[name] = 'open'
            except OSError as e:
                seen[name] = type(e).__name__
        attempt('port', lambda: socket.create_connection(('127.0.0.1', int(os.environ['PROBE_PORT'])), timeout=3).close())
        def unix():
            s = socket.socket(socket.AF_UNIX)
            try:
                s.connect(os.environ['PROBE_UNIX'])
            finally:
                s.close()
        attempt('unix', unix)
        repo = os.environ.get('PROBE_FETCH')
        if repo:
            folder = fetch(repo)
            seen['fetched'] = [folder, open(os.path.join(folder, 'weights.bin'), 'rb').read().decode()]
        with open(os.environ['PROBE_OUT'], 'w') as f:
            json.dump(seen, f)
        log('probe done')

    def synth(self, text, settings, seed, phonemes=None):
        raise SystemExit('not used')
'''

BOXED = sys.platform == 'darwin' or sys.platform.startswith('linux')


@pytest.fixture
def probe(env, monkeypatch):
    """A fake engine that tries to reach a port on this computer and a Unix socket outside the run folder."""
    import socket as pysocket

    (env / 'net_probe.py').write_text(textwrap.dedent(NET_PROBE))
    tcp = pysocket.socket()
    tcp.bind(('127.0.0.1', 0))
    tcp.listen(4)
    unix_path = os.path.join(tempfile.mkdtemp(prefix='ttsu-', dir='/tmp' if os.path.isdir('/tmp') else None), 'u.sock')
    unix = pysocket.socket(pysocket.AF_UNIX)
    unix.bind(unix_path)
    unix.listen(4)
    monkeypatch.setenv('PROBE_PORT', str(tcp.getsockname()[1]))
    monkeypatch.setenv('PROBE_UNIX', unix_path)
    monkeypatch.setenv('PROBE_OUT', str(env / 'probe.json'))
    monkeypatch.delenv('PROBE_FETCH', raising=False)

    def run(spec=None, **call):
        import json

        spec = spec or find('net_probe:Probe')
        engine_client.stop()
        engine_client.Engine('net-probe', spec, sys.executable).call('load', **call)
        return json.loads((env / 'probe.json').read_text())

    yield run
    tcp.close()
    unix.close()
    shutil.rmtree(os.path.dirname(unix_path), ignore_errors=True)


@pytest.mark.skipif(not BOXED, reason='engines are boxed on macOS and Linux')
@pytest.mark.parametrize('stdio', [False, True])
def test_engines_run_without_internet(probe, monkeypatch, stdio):
    """A compromised package in an engine's environment could read your files, but not send them anywhere: the engine
    process reaches no port (not even on this computer) and no socket outside its private run folder. It still
    answers on its own socket, so it works as before."""
    monkeypatch.setattr(engine_client, 'USE_STDIO', stdio)
    seen = probe()
    assert seen == {'port': 'PermissionError', 'unix': 'PermissionError'}, seen

    # an engine of your own whose description asks for internet, or every engine with the switch set: no box
    spec = copy.copy(find('net_probe:Probe'))  # descriptions are cached: change a copy
    spec.runtime = {**spec.runtime, 'network': True}
    assert probe(spec) == {'port': 'open', 'unix': 'open'}
    assert probe() == {'port': 'PermissionError', 'unix': 'PermissionError'}
    monkeypatch.setenv('TTS_TAKES_ENGINE_INTERNET', '1')
    assert probe() == {'port': 'open', 'unix': 'open'}


@pytest.mark.skipif(not BOXED, reason='engines are boxed on macOS and Linux')
def test_checks_in_an_engine_environment_are_boxed_too(probe, monkeypatch):
    """`tts-takes doctor` runs checks in an engine's Python: those start in the box as well, and the box's self test
    sees the difference."""
    from tts_takes import offline

    code = 'import os, socket\ntry:\n    socket.create_connection(("127.0.0.1", int(os.environ["PROBE_PORT"])), timeout=3)\n'
    code += '    print("open")\nexcept OSError as e:\n    print(type(e).__name__)\n'
    r = engine_client.run_in_engine(sys.executable, ['-c', code], find('kokoro'))
    assert r.stdout.strip() == 'PermissionError', r.stderr
    assert offline.self_test()[0]
    if sys.platform == 'darwin':  # nor can it ask the system to open an app or an address for it
        cmd = offline.command(['/usr/bin/lsappinfo', 'info', '-only', 'name', 'Finder'], find('kokoro'))
        assert 'Finder' not in subprocess.run(cmd, capture_output=True, text=True).stdout
    monkeypatch.setattr(offline, 'command', lambda cmd, spec=None, run_dir=None: list(cmd))  # no box at all
    assert offline.self_test() == (False, 'a boxed program could still connect')


@pytest.mark.skipif(not BOXED, reason='engines are boxed on macOS and Linux')
def test_an_engine_gets_its_model_from_tts_takes(probe, env, monkeypatch, fake_hf_hub):
    """An engine without internet asks for the Hugging Face model it needs (tts_takes_engine.fetch); tts-takes asks you,
    downloads it if the engine's description pins it, checks it and tells the engine where it is."""
    from tts_takes import models

    rev = 'a' * 40
    fake_hf_hub.add('org/voice', rev, {'weights.bin': b'the weights', 'config.json': b'{}'})
    spec = copy.copy(find('net_probe:Probe'))
    spec.models = {'hf_repo': 'org/voice', 'revision': rev, 'files': ['weights.bin'], 'full_snapshot': True}
    monkeypatch.setenv('PROBE_FETCH', 'org/voice')
    asked = []
    with pytest.raises(SystemExit, match='nothing downloaded'):
        probe(spec, on_ask=lambda q: asked.append(q) or False)
    assert len(asked) == 1 and 'org/voice' in asked[0] and spec.hf_local_dir('org/voice') in asked[0]
    assert fake_hf_hub.served == []

    seen = probe(spec, on_ask=lambda q: True)
    folder = spec.hf_local_dir('org/voice')
    assert seen['port'] == 'PermissionError' and seen['fetched'] == [folder, 'the weights']
    assert sorted(os.listdir(folder)) == ['config.json', 'weights.bin']

    # only what the description pins: asking for anything else downloads nothing, without even asking you
    monkeypatch.setenv('PROBE_FETCH', 'someone/else')
    with pytest.raises(SystemExit, match='does not pin'):
        probe(spec, on_ask=lambda q: pytest.fail('asked about a model the engine does not pin'))
    assert not models.hf_revision(spec, 'someone/else')


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='the seccomp filter is Linux')
def test_linux_engines_cannot_make_sockets_or_trace(env):
    """On Linux the box is a seccomp filter: no new socket of any kind, no io_uring, no tracing other programs."""
    from tts_takes import offline

    code = (
        'import ctypes, os, socket\n'
        'for fam in (socket.AF_INET, socket.AF_INET6, socket.AF_UNIX, socket.AF_NETLINK):\n'
        '    try:\n'
        '        socket.socket(fam, socket.SOCK_DGRAM).close()\n'
        '        print("open", fam)\n'
        '    except PermissionError:\n'
        '        pass\n'
        'a, b = socket.socketpair(); a.close(); b.close()\n'
        'libc = ctypes.CDLL(None, use_errno=True)\n'
        'print("ptrace", libc.ptrace(16, os.getppid(), None, None), ctypes.get_errno())\n'
        'print("uring", libc.syscall(425, 1, None), ctypes.get_errno())\n'
    )
    r = engine_client.run_in_engine(sys.executable, ['-c', code], find('fake_engine:Fake'))
    assert r.returncode == 0, r.stderr
    assert r.stdout.split('\n')[:2] == ['ptrace -1 1', 'uring -1 1'], r.stdout
    assert offline.status(find('fake_engine:Fake')) == (True, 'Linux seccomp filter')


def _bpf(prog, arch, nr):
    """Run a classic-BPF seccomp program (as offline.linux_filter makes it) on one system call."""
    import struct

    ops = [struct.unpack('=HBBI', prog[i : i + 8]) for i in range(0, len(prog), 8)]
    data = {0: nr, 4: arch}
    pc = acc = 0
    while True:
        code, jt, jf, k = ops[pc]
        if code == 0x20:
            acc = data[k]
        elif code == 0x06:
            return k
        elif code in (0x15, 0x35):
            hit = acc == k if code == 0x15 else acc >= k
            pc += jt if hit else jf
        else:
            raise AssertionError(f'unexpected op {code:#x}')
        pc += 1


@pytest.mark.parametrize('machine', ['x86_64', 'aarch64'])
def test_the_linux_filter_allows_only_what_engines_need(machine):
    """The filter, checked here on any system: the calls it is for fail with EPERM, everything else passes."""
    from tts_takes import offline

    prog = offline.linux_filter(machine)
    # the kernel's numbers (arch/x86/entry/syscalls/syscall_64.tbl, include/uapi/asm-generic/unistd.h), not the module's
    audit, sock, uring, ptrace, vm_read, vm_write = {
        'x86_64': (0xC000003E, 41, 425, 101, 310, 311),
        'aarch64': (0xC00000B7, 198, 425, 117, 270, 271),
    }[machine]
    allow, eperm = offline.SECCOMP_ALLOW, offline.SECCOMP_EPERM
    for nr in (sock, uring, ptrace, vm_read, vm_write):
        assert _bpf(prog, audit, nr) == eperm
    for nr in (0, 1, 3, 9, 56, 57, 63, 202, 222, 435):  # read, write, close, mmap, clone/openat, ..., clone3
        if nr not in (sock, uring, ptrace, vm_read, vm_write):
            assert _bpf(prog, audit, nr) == allow, nr
    assert _bpf(prog, audit, 0x40000000 | 41) == eperm  # the x32 ABI's socket()
    assert _bpf(prog, 0x40000003, 102) == eperm  # 32-bit socketcall: another architecture
    assert len(prog) % 8 == 0 and len(prog) // 8 < 64


def test_engine_commands_in_the_box(monkeypatch):
    """What the box wraps around an engine's command, per system."""
    from tts_takes import offline

    cmd = ['/venv/bin/python', '-m', 'tts_takes_engine', 'serve', '/run/x.sock', '{}']
    spec = find('kokoro')
    monkeypatch.setattr(offline.sys, 'platform', 'darwin')
    monkeypatch.setattr(offline.os.path, 'exists', lambda p: p == '/usr/bin/sandbox-exec')
    monkeypatch.setattr(offline.os.path, 'realpath', lambda p: p)
    boxed = offline.command(cmd, spec, run_dir='/private/tmp/run')
    assert boxed[:3] == ['/usr/bin/sandbox-exec', '-p', offline.MACOS_PROFILE] and boxed[-len(cmd) :] == cmd
    assert '(deny network*)' in boxed[2] and boxed[4] == 'RUN=/private/tmp/run'
    monkeypatch.setattr(offline.sys, 'platform', 'linux')
    monkeypatch.setattr(offline.platform, 'machine', lambda: 'x86_64')
    boxed = offline.command(cmd, spec)
    assert boxed[:4] == ['/venv/bin/python', '-S', '-c', offline.LINUX_BOOT] and boxed[5] == offline.linux_filter('x86_64').hex()
    assert boxed[4] == '["-m", "tts_takes_engine", "serve", "/run/x.sock", "{}"]'
    monkeypatch.setattr(offline.platform, 'machine', lambda: 'riscv64')
    assert offline.command(cmd, spec) == cmd and 'riscv64' in offline.status(spec)[1]
    monkeypatch.setattr(offline.sys, 'platform', 'win32')
    assert offline.command(cmd, spec) == cmd and not offline.status(spec)[0]
