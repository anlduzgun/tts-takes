"""Engine descriptions (specs.py): the main process knows an engine's settings without importing its code."""

import os
import subprocess
import sys
import textwrap

import pytest

SRC = os.path.join(os.path.dirname(__file__), '..', 'src')
sys.path.insert(0, SRC)
from tts_takes import specs  # noqa: E402


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('TTS_TAKES_HOME', str(tmp_path))
    return tmp_path


def test_shipped_engines(home):
    assert specs.known()[:2] == ['kokoro', 'chatterbox']
    k = specs.find('kokoro')
    assert k.adapter == 'adapter:KokoroEngine' and os.path.exists(os.path.join(k.folder, 'adapter.py'))
    assert k.defaults == {'voice': 'af_heart', 'speed': 1.0, 'lang': None, 'sentence_pause': 0.25, 'clause_pause': 0.1}
    assert list(k.controls) == ['voice', 'speed', 'sentence_pause', 'clause_pause', 'lang']
    assert k.controls['lang']['options'][0] is None  # "" in TOML means no value
    assert (k.deterministic, k.timed, k.phonemes, k.voices) == (True, True, True, 'list')
    assert {f['file'] for f in k.model_files()} == {'kokoro-v1.0.onnx', 'voices-v1.0.bin'}
    c = specs.find('chatterbox')
    assert c.defaults == {'ref': None, 'exaggeration': 0.5, 'cfg': 0.5, 'temperature': 0.8, 'deepen': 1.0}
    assert (c.deterministic, c.timed, c.phonemes) == (False, False, False)
    assert c.model_files() == []  # comes from Hugging Face, not plain downloads
    assert c.models['hf_repo'] == 'ResembleAI/chatterbox'


def test_model_dir_order(home, monkeypatch):
    k = specs.find('kokoro')
    monkeypatch.delenv('TTS_TAKES_KOKORO_DIR', raising=False)
    monkeypatch.delenv('XDG_CACHE_HOME', raising=False)
    assert k.model_dir() == os.path.expanduser('~/.cache/tts-takes/kokoro')
    monkeypatch.setenv('TTS_TAKES_KOKORO_DIR', '/env/dir')
    assert k.model_dir() == '/env/dir'
    assert k.model_dir({'model_dir': '/config/dir'}) == '/config/dir'
    monkeypatch.delenv('TTS_TAKES_KOKORO_DIR')
    monkeypatch.setenv('XDG_CACHE_HOME', '/xdg/cache')  # Linux users' cache folder is followed
    assert k.model_dir() == '/xdg/cache/tts-takes/kokoro'


def test_shipped_engines_are_pinned(home):
    """A new release or new weights could change the voice: the catalog names the versions it was tested with."""
    for name in ('kokoro', 'chatterbox'):
        packages = specs.find(name).runtime['packages']
        assert any('==' in p for p in packages), packages
    assert len(specs.find('chatterbox').models['revision']) == 40


def test_added_engine(home):
    d = home / 'engines' / 'mine'
    d.mkdir(parents=True)
    (d / 'engine.toml').write_text(
        textwrap.dedent(
            """
            name = "mine"
            adapter = "mine_pkg:Mine"
            [capabilities]
            seed = true
            [settings.speed]
            default = 1.0
            kind = "range"
            min = 0.5
            max = 2.0
            [settings.hidden]
            default = 3
            """
        )
    )
    assert 'mine' in specs.known()
    s = specs.find('mine')
    assert s.defaults == {'speed': 1.0, 'hidden': 3}
    assert list(s.controls) == ['speed']  # a setting without a kind is not shown on the page
    assert not s.deterministic


def test_name_must_match(home):
    d = home / 'engines' / 'other'
    d.mkdir(parents=True)
    (d / 'engine.toml').write_text('name = "different"\n')
    with pytest.raises(SystemExit, match='expected "other"'):
        specs.find('other')


def test_unknown_engine(home):
    with pytest.raises(SystemExit, match='unknown engine "nope"'):
        specs.find('nope')


def test_engine_given_as_a_class(home, tmp_path, monkeypatch):
    (tmp_path / 'legacy_engine.py').write_text(
        textwrap.dedent(
            """
            from tts_takes.engines import Engine

            class Legacy(Engine):
                '''An engine without a description.'''
                settings = {'voice': 'x', 'mode': None}
                controls = {'mode': {'kind': 'choice', 'options': [None, 'a']}}
                timed = True
            """
        )
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    s = specs.find('legacy_engine:Legacy')
    assert s.defaults == {'voice': 'x', 'mode': None}
    assert s.controls == {'mode': {'kind': 'choice', 'options': [None, 'a']}}
    assert (s.deterministic, s.timed, s.phonemes) == (False, True, False)
    assert s.about == 'An engine without a description.'


def test_project_does_not_import_engine_code(tmp_path):
    """Reading a project (and its engines' settings) must not import the adapters: they belong to the engines'
    own environments."""
    (tmp_path / 'script.txt').write_text('[a] Hello.\n')
    (tmp_path / 'tts-takes.toml').write_text(
        'script = "script.txt"\n'
        '[[takes]]\nname = "k"\nengine = "kokoro"\nspeed = 0.9\n'
        '[[takes]]\nname = "c"\nengine = "chatterbox"\nref = "kokoro:am_onyx@0.85"\n'
    )
    code = (
        'import sys; sys.path.insert(0, sys.argv[1]);'
        'from tts_takes.project import Project; p = Project(sys.argv[2]);'
        'assert p.takes["k"]["settings"]["speed"] == 0.9, p.takes;'
        'assert p.takes["c"]["settings"]["exaggeration"] == 0.5, p.takes;'
        'print(sorted(m for m in sys.modules if m.startswith("tts_takes.engines")))'
    )
    r = subprocess.run(
        [sys.executable, '-c', code, SRC, str(tmp_path / 'tts-takes.toml')], capture_output=True, text=True, check=True
    )
    assert r.stdout.strip() == '[]'
