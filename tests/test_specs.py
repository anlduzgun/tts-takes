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


def test_studio_imports_an_engine_class_only_when_a_config_names_it(home, tmp_path, monkeypatch):
    from tts_takes.project import Project

    (tmp_path / 'probe_engine.py').write_text(
        textwrap.dedent(
            """
            import pathlib
            pathlib.Path(__file__).with_name('imported').touch()
            from tts_takes.engines import Engine

            class Probe(Engine):
                settings = {'voice': 'x'}
            """
        )
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(specs, 'configured_classes_only', True)  # as in the studio and the MCP server
    with pytest.raises(SystemExit, match='only when a project config names it'):
        specs.find('probe_engine:Probe')  # named by a request or an agent
    assert not (tmp_path / 'imported').exists()
    with pytest.raises(SystemExit, match='only when a project config names it'):
        specs.find('os:system')

    (tmp_path / 'script.txt').write_text('[a] Hello.\n')
    (tmp_path / 'tts-takes.toml').write_text('[[takes]]\nname = "p"\nengine = "probe_engine:Probe"\n')
    from tts_takes import mcp

    config = tmp_path / 'tts-takes.toml'
    a = Project(str(config))
    name = 'probe_engine:Probe'
    assert a.takes['p']['engine'] == name and (tmp_path / 'imported').exists()
    # A cached class is still local to the project that declares it, including in MCP.
    other = tmp_path / 'other.toml'
    other.write_text('title = "Other"\n')
    b = Project(str(other))
    with pytest.raises(SystemExit, match='only when a project config names it'):
        specs.find(name)
    assert specs.find(name, project=a).defaults == {'voice': 'x'}
    assert mcp._clean_targets(a, [{'engine': name}])[0]['engine'] == name
    with pytest.raises(SystemExit, match='only when a project config names it'):
        mcp._clean_targets(b, [{'engine': name}])
    config.write_text('title = "Removed"\n')
    with pytest.raises(SystemExit, match='only when a project config names it'):
        specs.find(name, project=Project(str(config)))


def test_a_class_that_is_no_engine_is_a_message_not_a_crash(home, monkeypatch):
    for name in ('json:JSONDecoder', 'no_such_module_here:X', 'json:NoSuchClass'):
        with pytest.raises(SystemExit, match='cannot be used'):
            specs.find(name)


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


def test_piper_refreshes_only_official_starter_downloads(home):
    import re
    from pathlib import Path

    dest = home / 'engines' / 'piper'
    dest.mkdir(parents=True)
    original = Path(specs.catalog_folder('piper'), 'engine.toml').read_text(encoding='utf8')
    old = re.sub(r'/resolve/[a-f0-9]{40}/', '/resolve/main/', original)
    old = re.sub(r'^sha256 = ".+"$', '', old, flags=re.MULTILINE)
    old = old.replace('https://huggingface.co/', 'https://example.invalid/', 1)
    path = dest / 'engine.toml'
    path.write_text(old, encoding='utf8')
    custom, *official = specs.find('piper').model_files()
    assert 'sha256' not in custom and 'example.invalid' in custom['url']
    assert all(f['sha256'] and '/resolve/main/' not in f['url'] for f in official)
    assert path.read_text(encoding='utf8') == old


@pytest.mark.parametrize('name', ['chatterbox', 'qwen3-tts'])
def test_old_adapter_refresh_respects_local_edits(home, monkeypatch, name):
    import hashlib
    import re
    from pathlib import Path

    cat = Path(specs.catalog_folder(name))
    dest = home / 'engines' / name
    dest.mkdir(parents=True)
    old = re.sub(r'^revision = .*$', '', (cat / 'engine.toml').read_text(encoding='utf8'), flags=re.MULTILINE)
    old = re.sub(r'\[models.sha256\].*?(?=\[settings\.)', '', old, flags=re.DOTALL)
    (dest / 'engine.toml').write_text(old, encoding='utf8')
    adapter = dest / 'adapter.py'
    adapter.write_bytes(b'# original')
    monkeypatch.setitem(specs._OLD_ADAPTERS, name, {hashlib.sha256(adapter.read_bytes()).hexdigest()})
    current = specs.find(name)
    assert current.folder == str(cat) and current.models['revision']
    assert adapter.read_bytes() == b'# original' and (dest / 'engine.toml').read_text(encoding='utf8') == old
    adapter.write_bytes(b'# custom')
    specs._cache.clear()
    custom = specs.find(name)
    assert custom.folder == str(dest) and 'revision' not in custom.models


def test_every_catalog_engine_installs_from_a_complete_hash_lock(home, monkeypatch):
    """On every kind of host, every catalog engine that has an environment of its own names a lock file, and every
    package in it is pinned to one version with the SHA-256 of its files (scripts/update_locks.py writes them; CI's
    `--check` proves each complete and wheel-only on the platforms it serves). What an engine declares but never imports
    (`lock_excludes`, a demo web UI) is not in its lock at all."""
    import re
    from pathlib import Path

    reached = set()
    for platform, apple in (('linux', False), ('darwin', True), ('darwin', False), ('win32', False)):
        monkeypatch.setattr(specs, 'is_apple_silicon', lambda apple=apple: apple)
        monkeypatch.setattr(sys, 'platform', platform)
        specs._cache.clear()
        for name in specs.known():
            s = specs.find(name)
            if s.runtime.get('kind', 'python') != 'python':
                continue
            lock = Path(s.folder) / s.runtime['lock']
            reached.add(lock)
            text = lock.read_text(encoding='utf-8')
            assert text.startswith('# This file was autogenerated by uv') and 'python scripts/update_locks.py' in text
            entries = re.split(r'\n(?=\S)', text.split('\n', 2)[2].strip())
            for entry in entries:
                head = entry.splitlines()[0]
                assert re.match(r'^[A-Za-z0-9_.\-]+==[^\s;]+', head), head
                hashes = re.findall(r'--hash=sha256:([0-9a-f]+)', entry)
                assert hashes and all(len(h) == 64 for h in hashes), head
            locked = {e.split('==')[0].lower() for e in entries}
            for package in s.runtime['packages']:
                assert re.match(r'[A-Za-z0-9_.\-]+', package).group(0).lower() in locked, (name, package)
            assert {'setuptools', 'numpy', 'soundfile'} <= locked  # what tts-takes-engine needs, and builds with
            assert not locked & set(s.runtime.get('lock_excludes', [])), (name, platform)
    assert reached == set(Path(specs.catalog_folder('kokoro')).parent.glob('*/*.lock'))  # no lock left unused
    assert 'gradio' in specs.read(specs.catalog_folder('chatterbox')).runtime['lock_excludes']
    specs._cache.clear()
