"""The long-lived engine process (tts_takes_engine.host) and the client side (tts_takes.engine_client), with a small
fake engine so no speech model is needed."""

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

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
        assert os.environ['HF_TOKEN']=='fake-hf'
        assert os.environ['TTS_TAKES_MODELS_DIR'].endswith('weights')""",
        )
    )
    spec = find('chatterbox')
    spec.adapter = 'fake_engine:Fake'
    spec.folder = str(env)
    worker = engine_client.Engine('chatterbox', spec, sys.executable, {'api_key': 'unused'})
    assert worker.call('load')['fresh']
    assert engine_client._worker_env('gemini-tts')['GEMINI_API_KEY'] == 'fake-gemini'
    assert engine_client._worker_env('third-party')['OPENAI_API_KEY'] == 'fake-openai'
