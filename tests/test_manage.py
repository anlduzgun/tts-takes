"""`tts-takes engine add | remove | update` and the shared model download, without uv or the network: uv's commands are
recorded, and the "environment" it would make is this Python, so the added engine really runs."""

import hashlib
import os
import shutil
import sys
import tempfile
import textwrap

import pytest
import soundfile as sf

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
ENGINE_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'engine', 'src'))
sys.path.insert(0, SRC)
from tts_takes import engine_client, manage, models, specs  # noqa: E402
from tts_takes.generate import engine_python  # noqa: E402

ENGINE_TOML = """
name = "tone"
title = "Tone"
adapter = "adapter:Tone"
license = "MIT"
[runtime]
kind = "python"
python = "3.11"
packages = ["tone-maker>=1"]
[settings.freq]
default = 440
kind = "range"
"""

ADAPTER = """
import numpy as np
from tts_takes_engine import Engine

class Tone(Engine):
    def synth(self, text, settings, seed, phonemes=None):
        sr = 8000
        t = np.arange(sr) / sr
        return (0.3 * np.sin(2 * np.pi * float(settings['freq']) * t)).astype(np.float32), sr
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    src = tmp_path / 'tone'
    src.mkdir()
    (src / 'engine.toml').write_text(textwrap.dedent(ENGINE_TOML))
    (src / 'adapter.py').write_text(textwrap.dedent(ADAPTER))
    run = tempfile.mkdtemp(prefix='ttsm-', dir='/tmp' if os.path.isdir('/tmp') else None)
    monkeypatch.setenv('TTS_TAKES_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TTS_TAKES_RUN', run)
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join([SRC, ENGINE_SRC]))
    monkeypatch.delenv('TTS_TAKES_YES', raising=False)
    cmds = []

    def fake_run(cmd):
        cmds.append(cmd[1:3])
        if cmd[1] == 'venv':  # the environment uv would make: this Python, behind a small script
            os.makedirs(os.path.join(cmd[-1], 'bin'), exist_ok=True)
            py = os.path.join(cmd[-1], 'bin', 'python')
            with open(py, 'w') as f:
                f.write(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
            os.chmod(py, 0o755)

    monkeypatch.setattr(manage, '_run', fake_run)
    monkeypatch.setattr(manage, '_uv', lambda: 'uv')
    specs._cache.clear()
    yield {'src': src, 'cmds': cmds, 'home': tmp_path / 'home'}
    engine_client.stop()
    shutil.rmtree(run, ignore_errors=True)
    specs._cache.clear()


def test_add_a_folder_then_use_it(env, tmp_path):
    target = manage.add(str(env['src']), yes=True)
    assert env['cmds'] == [['venv', '--quiet'], ['pip', 'install']]
    assert sorted(os.listdir(target)) == ['adapter.py', 'engine.toml', 'venv']
    spec = specs.find('tone')
    assert spec.folder == target and spec.defaults == {'freq': 440}
    py = engine_python(None, 'tone')
    assert py == manage.venv_python('tone')
    e = engine_client.Engine('tone', spec, py)
    out = str(tmp_path / 'a.wav')
    e.call('synth', job={'text': 'x', 'settings': {'freq': 220}, 'seed': 1, 'out': out, 'label': 'a'})
    assert sf.info(out).samplerate == 8000
    with pytest.raises(SystemExit, match='already added'):
        manage.add(str(env['src']), yes=True)


def test_add_asks_and_cleans_up(env, monkeypatch):
    with pytest.raises(SystemExit, match='Not a terminal'):
        manage.add(str(env['src']))  # pytest's stdin is not a terminal: nothing happens without --yes
    assert not (env['home'] / 'engines' / 'tone').exists()

    def broken(cmd):
        raise SystemExit('uv failed')

    monkeypatch.setattr(manage, '_run', broken)
    with pytest.raises(SystemExit, match='uv failed'):
        manage.add(str(env['src']), yes=True)
    assert not (env['home'] / 'engines' / 'tone').exists()  # a half-made engine is not left behind


def test_add_from_the_catalog_needs_a_known_name(env):
    with pytest.raises(SystemExit, match='neither an engine in the catalog'):
        manage.add('no-such-engine', yes=True)


def test_update_keeps_your_edits_as_bak(env, monkeypatch):
    target = manage.add(str(env['src']), yes=True)
    cat = env['src'].parent / 'catalog'
    shutil.copytree(env['src'], cat / 'tone')
    (cat / 'tone' / 'adapter.py').write_text(ADAPTER + '\n# newer\n')
    monkeypatch.setattr(manage, 'catalog_folder', lambda n: str(cat / n) if n == 'tone' else None)
    with open(os.path.join(target, 'adapter.py'), 'a') as f:
        f.write('# my edit\n')
    manage.update('tone', yes=True)
    assert open(os.path.join(target, 'adapter.py')).read().endswith('# newer\n')
    assert open(os.path.join(target, 'adapter.py.bak')).read().endswith('# my edit\n')
    assert env['cmds'][-1] == ['pip', 'install']


def test_remove(env):
    manage.add(str(env['src']), yes=True)
    manage.remove('tone', yes=True)
    assert not (env['home'] / 'engines' / 'tone').exists()
    with pytest.raises(SystemExit, match='unknown engine'):
        specs.find('tone')


def _model_spec(tmp_path, data, sha):
    srv = tmp_path / 'server'
    srv.mkdir(exist_ok=True)
    (srv / 'm.bin').write_bytes(data)
    return specs.EngineSpec(
        {
            'name': 'm',
            'license': 'CC0',
            'models': {
                'default_dir': str(tmp_path / 'models'),
                'base_url': srv.as_uri() + '/',
                'files': [{'file': 'm.bin', 'size': '4 B', 'sha256': sha}],
            },
        },
        'test',
    )


def test_model_download_asks_and_checks(tmp_path):
    data = b'abcd'
    spec = _model_spec(tmp_path, data, hashlib.sha256(data).hexdigest())
    questions = []
    with pytest.raises(SystemExit, match='nothing downloaded'):
        models.ensure(spec, {}, lambda q: questions.append(q) or False, log=lambda m: None)
    assert 'm.bin (4 B)' in questions[0] and 'Licence: CC0' in questions[0]
    assert models.ensure(spec, {}, lambda q: True, log=lambda m: None) is True
    assert (tmp_path / 'models' / 'm.bin').read_bytes() == data
    assert models.ensure(spec, {}, lambda q: 1 / 0) is False  # nothing missing: not asked again


def test_model_download_rejects_a_wrong_file(tmp_path):
    spec = _model_spec(tmp_path, b'evil', hashlib.sha256(b'good').hexdigest())
    with pytest.raises(SystemExit, match='checksum'):
        models.ensure(spec, {}, lambda q: True, log=lambda m: None)
    assert os.listdir(tmp_path / 'models') == []


def test_init_comments_out_takes_of_missing_engines(env, monkeypatch):
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib

    from tts_takes import cli

    text = '# config\nscript = "s.txt"\n\n[[takes]]\nname = "a"\nengine = "tone"\nfreq = 300\n\n'
    text += '[[takes]]\nname = "b"\nengine = "zzz"\n'
    monkeypatch.setattr(manage, '_uv', lambda: 'uv')
    manage.add(str(env['src']), yes=True)
    out, missing = cli._only_installed_takes(text)
    assert missing == ['zzz']
    cfg = tomllib.loads(out)
    assert [t['name'] for t in cfg['takes']] == ['a'] and '# name = "b"' in out
