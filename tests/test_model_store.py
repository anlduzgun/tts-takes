"""The central model store: where model files go and are found (models_root, legacy folders reused), what engines and
their weights take on disk, Download & Install as one cancellable job, freeing space, and the models-folder preference;
and the engine recipes that use it (piper, qwen3-tts, and where the kokoro and chatterbox adapters look).

Everything happens under tmp_path: the home folder, the caches (XDG_CACHE_HOME, HF_HUB_CACHE) and the engine run
folder, so neither the real home nor a running engine is touched; downloads come from file:// URLs or fakes, and every
heavy module an adapter imports (piper, mlx, torch, huggingface_hub) is faked."""

import gc
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import textwrap
import threading
import time
import types
import weakref
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient

SRC = os.path.join(os.path.dirname(__file__), '..', 'src')
ENGINE_SRC = os.path.join(os.path.dirname(__file__), '..', 'engine', 'src')
sys.path.insert(0, SRC)
from tts_takes import engine_client, manage, models, secrets, specs  # noqa: E402
from tts_takes.api import engine_ops  # noqa: E402
from tts_takes.api.app import create_app  # noqa: E402
from tts_takes.api.events import JobCancelled, JobManager, JobNotCancellable  # noqa: E402

ENV_VARS = (
    'TTS_TAKES_MODELS_DIR',
    'XDG_CACHE_HOME',
    'HF_HOME',
    'HF_HUB_CACHE',
    'HUGGINGFACE_HUB_CACHE',
    'TTS_TAKES_YES',
    'GEMINI_API_KEY',
    'GOOGLE_API_KEY',
)
ENGINES = ('kokoro', 'chatterbox', 'piper', 'qwen3_tts', 'qwen3-tts', 'tone', 'foo')


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    for e in ENGINES:
        monkeypatch.delenv(f'TTS_TAKES_{e.upper()}_DIR', raising=False)
        monkeypatch.delenv(f'TTS_TAKES_{e.upper()}_PYTHON', raising=False)
    home = tmp_path / 'home'
    monkeypatch.setenv('TTS_TAKES_HOME', str(home))
    monkeypatch.setenv('TTS_TAKES_SECRET_BACKEND', 'file')
    # the caches (legacy downloads, Hugging Face) and the engine run folder: never the real ones
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
    monkeypatch.setenv('HF_HUB_CACHE', str(tmp_path / 'hf' / 'hub'))
    run = tempfile.mkdtemp(prefix='ttsms-', dir='/tmp' if os.path.isdir('/tmp') else None)  # socket paths must be short
    monkeypatch.setenv('TTS_TAKES_RUN', run)
    stopped = []
    monkeypatch.setattr(engine_client, 'stop', lambda name=None, wait=10.0: stopped.append(name) or 0)
    specs._cache.clear()
    engine_ops.invalidate_hub_cache()
    engine_ops._kokoro_voices_cache.clear()
    yield {'tmp': tmp_path, 'home': home, 'stopped': stopped}
    specs._cache.clear()
    engine_ops.invalidate_hub_cache()
    shutil.rmtree(run, ignore_errors=True)


def _write(path, data=b'x' * 5000):
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    return path


def _fake_installed(home, name, with_toml=False):
    """Make an engine look installed: ~/.tts-takes/engines/<name>/venv/bin/python (and its description if asked)."""
    d = home / 'engines' / name
    _write(d / 'venv' / 'bin' / 'python', b'#!/bin/sh\n' + b'#' * 4000)
    if with_toml:
        shutil.copy(os.path.join(specs.catalog_folder(name), 'engine.toml'), d / 'engine.toml')
    specs._cache.clear()
    return d


def _kokoro_files(folder):
    _write(folder / 'kokoro-v1.0.onnx')
    os.makedirs(folder, exist_ok=True)
    with zipfile.ZipFile(folder / 'voices-v1.0.bin', 'w') as zf:
        zf.writestr('af_heart.npy', b'not an array')


def _piper_files(folder, extra=()):
    for v in ('tr_TR-dfki-medium', 'en_US-lessac-medium', *extra):
        _write(folder / f'{v}.onnx')
        _write(folder / f'{v}.onnx.json', b'{}')


def _chatterbox_hf_cache(env):
    m = specs.find('chatterbox').models
    snap = env['tmp'] / 'hf' / 'hub' / ('models--' + m['hf_repo'].replace('/', '--')) / 'snapshots' / m['revision']
    for f in m['files']:
        _write(snap / f)
    return snap.parent.parent


def _wait_job(tc, job_id, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = next((j for j in tc.get('/api/jobs').json()['jobs'] if j['id'] == job_id), None)
        if job and job['status'] in ('done', 'failed', 'cancelled'):
            return job
        time.sleep(0.03)
    raise AssertionError(f'job {job_id} did not finish')


def _no_spawns(monkeypatch):
    """Any engine process or subprocess started from here on fails the test."""

    def boom(*a, **k):
        raise AssertionError(f'started a process: {a[:1]}')

    monkeypatch.setattr(engine_ops.subprocess, 'run', boom)
    monkeypatch.setattr(engine_ops.subprocess, 'Popen', boom)
    monkeypatch.setattr(engine_client, 'Engine', boom)


# --- where model files go and are found -------------------------------------------------------------------------------


def test_models_root_env_then_preference_then_default(env, monkeypatch):
    assert specs.models_root() == str(env['home'] / 'models') and not specs.custom_models_root()
    assert specs.find('piper').central_model_dir() == str(env['home'] / 'models' / 'piper')
    secrets.save_preferences({'models_dir': str(env['tmp'] / 'pref')})
    assert specs.models_root() == str(env['tmp'] / 'pref') and specs.custom_models_root()
    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', str(env['tmp'] / 'envdir'))
    assert specs.models_root() == str(env['tmp'] / 'envdir')
    assert specs.find('kokoro').central_model_dir() == str(env['tmp'] / 'envdir' / 'kokoro')
    monkeypatch.delenv('TTS_TAKES_MODELS_DIR')
    secrets.save_preferences({'models_dir': None})
    assert specs.models_root() == str(env['home'] / 'models')


def test_kokoro_folders_central_and_legacy(env, monkeypatch):
    k = specs.find('kokoro')
    legacy = env['tmp'] / 'cache' / 'tts-takes' / 'kokoro'
    central = env['home'] / 'models' / 'kokoro'
    assert k.legacy_model_dir() == str(legacy)
    assert k.model_dir() == str(legacy)  # nothing anywhere: the default folder, as before
    assert k.download_dir() == str(central)  # but new downloads go to the store
    assert [f['file'] for f in models.missing(k)] == ['kokoro-v1.0.onnx', 'voices-v1.0.bin']

    _kokoro_files(legacy)  # downloaded by an earlier version: found, not fetched again
    assert k.model_dir() == str(legacy) and models.missing(k) == []
    _kokoro_files(central)  # the store wins once it has them
    assert k.model_dir() == str(central)

    shutil.rmtree(central)
    shutil.rmtree(legacy)
    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', str(env['tmp'] / 'mine'))  # a chosen models folder, nothing anywhere
    assert k.model_dir() == str(env['tmp'] / 'mine' / 'kokoro') == k.download_dir()


def test_hf_local_dir_and_allow_patterns(env):
    c, q = specs.find('chatterbox'), specs.find('qwen3-tts')
    assert c.hf_local_dir() == str(env['home'] / 'models' / 'chatterbox' / 'ResembleAI--chatterbox')
    assert engine_ops.hf_allow_patterns(c) == list(c.models['files'])  # pinned revision: exactly its files
    assert engine_ops.hf_allow_patterns(q) is None  # pinned full snapshot
    spec = specs.EngineSpec({'name': 'x', 'models': {'hf_repo': 'a/b', 'allow_patterns': ['*.json']}}, 'test')
    assert engine_ops.hf_allow_patterns(spec) == ['*.json']
    assert engine_ops.parse_size('about 1.3 GB') == 1_300_000_000
    assert engine_ops.parse_size('~353 MB') == 353_000_000 and engine_ops.parse_size('5 KB') == 5000
    assert engine_ops.parse_size('about 3 GB') == 3_000_000_000 and engine_ops.parse_size(None) is None


def test_engine_processes_are_told_the_models_folder(env, monkeypatch):
    spec = specs.find('piper')
    cfg = engine_client._config(spec, {})
    before = engine_client._key(sys.executable, cfg)
    secrets.save_preferences({'models_dir': str(env['tmp'] / 'elsewhere')})
    assert engine_client._key(sys.executable, cfg) != before  # a changed models folder never reuses a process

    seen = {}

    class Started(Exception):
        pass

    def fake_popen(cmd, **kw):
        seen.update(kw)
        raise Started

    monkeypatch.setattr(engine_client.subprocess, 'Popen', fake_popen)
    with pytest.raises(Started):
        engine_client.Engine('piper', spec, sys.executable)._spawn()
    assert seen['env']['TTS_TAKES_MODELS_DIR'] == str(env['tmp'] / 'elsewhere')
    assert seen['env']['TTS_TAKES_HOME'] == str(env['home'])  # the rest of the environment is passed on


# --- voices without engine processes ----------------------------------------------------------------------------------


def test_piper_and_qwen3_voices_without_engine_process(env, monkeypatch):
    piper, qwen = specs.find('piper'), specs.find('qwen3-tts')
    _no_spawns(monkeypatch)

    def no_list(project, engine):
        if engine == 'gemini-tts':  # built in: its voices are read in this process
            return []
        raise AssertionError(f'asked the {engine} engine process for its voices')

    monkeypatch.setattr(engine_ops, 'list_voices', no_list)
    plain_adapter = sys.modules.get('adapter')
    consts = engine_ops.adapter_constants(piper)
    assert consts['DEFAULT_VOICES'] and sys.modules.get('adapter') is plain_adapter  # loaded under a name of its own
    assert engine_ops._engine_voices(None, piper) == list(consts['DEFAULT_VOICES'])  # nothing downloaded yet

    _piper_files(env['home'] / 'models' / 'piper', extra=('de_DE-thorsten-high',))
    voices = engine_ops._engine_voices(None, piper)
    assert voices == ['de_DE-thorsten-high', 'en_US-lessac-medium', 'tr_TR-dfki-medium']
    meta = engine_ops._voice_meta(piper, voices)
    assert meta['de_DE-thorsten-high'] == 'de_DE · high'  # not in the adapter's list: from the file name
    assert meta['tr_TR-dfki-medium'] == consts['VOICE_META']['tr_TR-dfki-medium']

    qc = engine_ops.adapter_constants(qwen)
    assert engine_ops._engine_voices(None, qwen) == list(qc['VOICES']) and 'Ryan' in qc['VOICES']
    assert engine_ops._voice_meta(qwen, qc['VOICES']) == {v: qc['VOICE_META'][v] for v in qc['VOICES'] if v in qc['VOICE_META']}

    # in the hub too, with both installed: still no process started
    _fake_installed(env['home'], 'piper')
    _fake_installed(env['home'], 'qwen3-tts')
    hub = {e['name']: e for e in engine_ops._hub_engines_static()}
    assert hub['piper']['voices'] == voices and hub['qwen3-tts']['voices'] == list(qc['VOICES'])


def test_adapter_constants_never_raise(env, tmp_path):
    d = tmp_path / 'broken'
    _write(d / 'adapter.py', b'import no_such_module_here\nVOICES = ["a"]\n')
    spec = specs.EngineSpec({'name': 'broken', 'adapter': 'adapter:X'}, 'test', str(d))
    assert engine_ops.adapter_constants(spec) == {}
    assert engine_ops.adapter_constants(specs.EngineSpec({'name': 'nofolder'}, 'test')) == {}
    _write(d / 'adapter.py', b'VOICES = ["a", "b"]\n_PRIVATE = 1\nlower = 2\n')
    os.utime(d / 'adapter.py', ns=(1, 10**9))
    assert engine_ops.adapter_constants(spec) == {'VOICES': ['a', 'b']}  # a changed file is read again
    assert '_tts_takes_meta_broken' in sys.modules


# --- disk usage -------------------------------------------------------------------------------------------------------


def test_dir_bytes_links_and_cache(env, tmp_path):
    d = tmp_path / 'tree'
    big = _write(tmp_path / 'outside' / 'big.bin', b'b' * 300_000)
    outside_dir = tmp_path / 'outside_dir'
    _write(outside_dir / 'huge.bin', b'h' * 500_000)
    _write(d / 'a.bin', b'a' * 100_000)
    os.link(d / 'a.bin', d / 'a-hardlink.bin')  # counted once
    os.symlink(big, d / 'link-to-big')  # not followed by default; followed once with follow_files=True
    os.symlink(big, d / 'link-to-big-2')  # same target inode: still counted once
    os.symlink(outside_dir, d / 'dir-link')  # directory symlinks are never followed
    os.symlink(tmp_path / 'does-not-exist', d / 'broken-link')  # broken symlinks are ignored
    _write(d / 'sub' / 'c.bin', b'c' * 50_000)
    n = engine_ops.dir_bytes(str(d))
    assert 150_000 <= n < 300_000
    followed = engine_ops.dir_bytes(str(d), follow_files=True)
    assert 450_000 <= followed < 700_000  # 100k + 50k + 300k once (not 600k, and dir-link 500k excluded)
    assert engine_ops.dir_bytes(str(d)) == n  # cache keys (path, follow_files) separately
    assert engine_ops.dir_bytes(str(tmp_path / 'missing')) == 0 and engine_ops.dir_bytes(None) == 0

    _write(d / 'later.bin', b'l' * 200_000)
    assert engine_ops.dir_bytes(str(d)) == n  # reused ...
    assert engine_ops.dir_bytes(str(d), fresh=True) > n  # ... unless asked fresh
    _write(d / 'later2.bin', b'l' * 200_000)
    engine_ops.invalidate_hub_cache()  # which forgets every size
    assert engine_ops.dir_bytes(str(d)) >= n + 400_000


def test_weights_info_follows_hf_cache_symlink_blobs(env, tmp_path):
    """HF Xet / content-addressed cache stores blobs as symlinks outside the repo dir; weights_info counts each once."""
    cb = specs.find('chatterbox')
    rev = cb.models['revision']
    hf_hub = env['tmp'] / 'hf' / 'hub'
    repo_dir = hf_hub / 'models--ResembleAI--chatterbox'
    shared_blobs = env['tmp'] / 'hf' / 'blobs' / 'ab'
    snap = repo_dir / 'snapshots' / rev
    snap.mkdir(parents=True, exist_ok=True)
    (repo_dir / 'blobs').mkdir(parents=True, exist_ok=True)
    for idx, fname in enumerate(cb.models['files']):
        target = _write(shared_blobs / f'sha256-{idx}', b'w' * 200_000)
        blob_link = repo_dir / 'blobs' / f'blob-{idx}'
        os.symlink(target, blob_link)
        os.symlink(blob_link, snap / fname)
    expected_min = len(cb.models['files']) * 200_000
    w = engine_ops.weights_info(cb)
    assert w['weights_location'] == 'hf_cache' and w['complete'] is True
    assert expected_min <= w['weights_bytes'] < expected_min * 2  # real target sizes counted once, not twice or ~0


def test_weights_info_locations(env, monkeypatch):
    piper, kokoro, cb, qwen = (specs.find(n) for n in ('piper', 'kokoro', 'chatterbox', 'qwen3-tts'))
    none = engine_ops.weights_info(qwen)
    assert none == {'weights_path': None, 'weights_location': 'none', 'weights_bytes': 0, 'complete': False}

    _piper_files(env['home'] / 'models' / 'piper')
    w = engine_ops.weights_info(piper)
    assert w['weights_location'] == 'central' and w['complete'] and w['weights_bytes'] > 20_000
    assert w['weights_path'] == str(env['home'] / 'models' / 'piper')

    _kokoro_files(env['tmp'] / 'cache' / 'tts-takes' / 'kokoro')
    w = engine_ops.weights_info(kokoro)
    assert w['weights_location'] == 'legacy_cache' and w['complete'] and w['weights_bytes'] > 0
    assert engine_ops._models_state(kokoro)[:2] == (True, [])

    repo_dir = _chatterbox_hf_cache(env)
    w = engine_ops.weights_info(cb)
    assert (w['weights_path'], w['weights_location'], w['complete']) == (str(repo_dir), 'hf_cache', True)
    assert w['weights_bytes'] > 0
    ready, missing, where = engine_ops._models_state(cb)
    assert ready and missing == [] and where == engine_ops.hf_hub_dir()  # reused where it is, no download

    mine = env['tmp'] / 'my-piper'
    _write(mine / 'tr_TR-dfki-medium.onnx')
    monkeypatch.setenv('TTS_TAKES_PIPER_DIR', str(mine))
    engine_ops.invalidate_hub_cache()
    w = engine_ops.weights_info(piper)
    assert w['weights_location'] == 'custom' and w['weights_path'] == str(mine) and not w['complete']

    gem = specs.find('gemini-tts')
    assert engine_ops.engine_disk_usage(gem) == {
        'venv_bytes': 0,
        'venv_path': None,
        'weights_bytes': 0,
        'weights_path': None,
        'weights_location': 'none',
    }


@pytest.mark.parametrize(
    'system, machine, title, module, repo',
    [
        ('linux', 'x86_64', 'Qwen3-TTS (PyTorch)', 'qwen_tts', 'Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice'),
        ('linux', 'arm64', 'Qwen3-TTS (PyTorch)', 'qwen_tts', 'Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice'),
        ('darwin', 'x86_64', 'Qwen3-TTS (PyTorch)', 'qwen_tts', 'Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice'),
        ('darwin', 'arm64', 'Qwen3-TTS (MLX)', 'mlx_audio', 'mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-4bit'),
    ],
)
def test_hub_adapts_qwen3_to_server_hardware(env, monkeypatch, system, machine, title, module, repo):
    monkeypatch.setattr(sys, 'platform', system)
    monkeypatch.setattr('platform.machine', lambda: machine)
    specs._cache.clear()
    engine_ops.invalidate_hub_cache()
    spec = specs.find('qwen3-tts')
    assert spec.title == title and spec.runtime['module'] == module and spec.models['hf_repo'] == repo
    hub = {e['name']: e for e in engine_ops._hub_engines_static()}
    assert hub['qwen3-tts']['runnable'] is True
    assert hub['qwen3-tts']['availability'] == 'installable'
    assert hub['qwen3-tts']['title'] == title
    assert all(hub[name]['runnable'] for name in ('kokoro', 'piper', 'chatterbox', 'gemini-tts'))


@pytest.mark.parametrize(
    'system, machine, supported', [('linux', 'arm64', False), ('darwin', 'x86_64', False), ('darwin', 'arm64', True)]
)
def test_hub_gates_apple_silicon_only_recipes(env, monkeypatch, system, machine, supported):
    _write(
        env['home'] / 'engines' / 'mlx-only' / 'engine.toml',
        b'name = "mlx-only"\ntitle = "MLX Only"\nadapter = "adapter:X"\n'
        b'[runtime]\nkind = "python"\nrequires_apple_silicon = true\npackages = ["mlx-audio"]\nmodule = "mlx_audio"\n',
    )
    monkeypatch.setattr(sys, 'platform', system)
    monkeypatch.setattr('platform.machine', lambda: machine)
    specs._cache.clear()
    engine_ops.invalidate_hub_cache()
    hub = {e['name']: e for e in engine_ops._hub_engines_static()}
    assert hub['mlx-only']['runnable'] is supported
    assert hub['mlx-only']['availability'] == ('installable' if supported else 'apple_silicon_only')


def test_old_installs_pick_up_platform_hints_without_reinstalling(env):
    folder = _fake_installed(env['home'], 'kokoro', with_toml=True)
    recipe = folder / 'engine.toml'
    old = recipe.read_text(encoding='utf-8').replace('Fast on CPU', '~0.1x RTF (sub-second on Apple Silicon)')
    recipe.write_text(old, encoding='utf-8')
    assert specs.find('kokoro').specs['speed_note'] == 'Fast on CPU'
    assert recipe.read_text(encoding='utf-8') == old


def test_engine_disk_usage_and_hub_fields(env):
    _fake_installed(env['home'], 'piper')
    _piper_files(env['home'] / 'models' / 'piper')
    du = engine_ops.engine_disk_usage(specs.find('piper'))
    assert du['venv_bytes'] > 0 and du['venv_path'] == str(env['home'] / 'engines' / 'piper' / 'venv')
    assert du['weights_location'] == 'central' and du['weights_bytes'] > 0

    tc = TestClient(create_app())
    body = tc.get('/api/hub/engines').json()
    assert body['models_root'] == str(env['home'] / 'models')
    hub = {e['name']: e for e in body['engines']}
    p = hub['piper']
    assert p['installed'] and p['models_ready'] and p['venv_bytes'] == du['venv_bytes']
    assert (p['weights_location'], p['weights_path']) == ('central', str(env['home'] / 'models' / 'piper'))
    assert p['download_dir'] == str(env['home'] / 'models' / 'piper') and p['weights_bytes'] > 0
    assert hub['chatterbox']['download_dir'] == specs.find('chatterbox').hf_local_dir()
    assert hub['chatterbox']['weights_location'] == 'none' and hub['chatterbox']['missing_models']
    assert hub['qwen3-tts']['download_dir'] == specs.find('qwen3-tts').hf_local_dir()
    g = hub['gemini-tts']
    assert (g['download_dir'], g['weights_location'], g['weights_bytes'], g['venv_bytes']) == (None, 'none', 0, 0)
    previews = [e for e in body['engines'] if e['availability'] in ('catalog_preview', 'connector_roadmap')]
    assert previews and all(
        (e['weights_bytes'], e['venv_bytes'], e['weights_path'], e['weights_location'], e['download_dir'])
        == (0, 0, None, 'none', None)
        for e in previews
    )


def test_legacy_cache_reused_by_hub_and_setup(env, monkeypatch):
    legacy = env['tmp'] / 'cache' / 'tts-takes' / 'kokoro'
    _kokoro_files(legacy)
    _fake_installed(env['home'], 'kokoro')
    monkeypatch.setattr(models, 'download_file', lambda *a, **k: (_ for _ in ()).throw(AssertionError('downloaded')))
    tc = TestClient(create_app())
    k = {e['name']: e for e in tc.get('/api/hub/engines').json()['engines']}['kokoro']
    assert k['models_ready'] and k['missing_models'] == [] and k['model_dir'] == str(legacy)
    assert k['weights_location'] == 'legacy_cache' and k['weights_path'] == str(legacy)
    assert k['voices'] == ['af_heart']
    hub = {e['name']: e for e in tc.get('/api/hub/engines').json()['engines']}
    boxed = sys.platform == 'darwin' or sys.platform.startswith('linux')
    assert k['internet']['blocked'] is boxed and hub['gemini-tts']['internet'] is None  # cloud: runs in tts-takes

    job = _wait_job(tc, tc.post('/api/hub/engines/kokoro/setup', json={'confirm': True}).json()['id'])
    assert job['status'] == 'done', job
    assert job['result'] == {'engine': 'kokoro', 'installed': False, 'downloaded': 0, 'weights_path': str(legacy)}
    assert not (env['home'] / 'models' / 'kokoro').exists()


def test_storage_summary(env):
    _fake_installed(env['home'], 'piper')
    _piper_files(env['home'] / 'models' / 'piper')
    _kokoro_files(env['tmp'] / 'cache' / 'tts-takes' / 'kokoro')
    tc = TestClient(create_app())
    s = tc.get('/api/hub/storage').json()
    assert s['models_root'] == str(env['home'] / 'models') and s['engines_root'] == str(env['home'] / 'engines')
    items = {i['name']: i for i in s['items']}
    assert {'kokoro', 'chatterbox', 'piper', 'qwen3-tts'} <= set(items) and 'gemini-tts' not in items
    assert items['piper']['installed'] and items['piper']['venv_bytes'] > 0 and items['piper']['weights_location'] == 'central'
    assert items['kokoro']['weights_location'] == 'legacy_cache' and items['kokoro']['venv_bytes'] == 0
    assert items['qwen3-tts']['weights_bytes'] == 0 and items['qwen3-tts']['weights_path'] is None
    assert s['total_weights_bytes'] == sum(i['weights_bytes'] for i in s['items']) > 0
    assert s['total_venv_bytes'] == sum(i['venv_bytes'] for i in s['items']) >= items['piper']['venv_bytes'] > 0
    keys = {'name', 'title', 'installed', 'weights_bytes', 'venv_bytes', 'weights_path', 'weights_location'}
    assert set(items['piper']) >= keys


# --- jobs that can be cancelled ---------------------------------------------------------------------------------------


class RecordingBus:
    def __init__(self):
        self.events = []

    def publish(self, event, data):
        json.dumps(data)  # what goes to the page must be JSON
        self.events.append((event, data))


def _wait(jm, job_id, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = jm.get(job_id)
        if j['status'] in ('done', 'failed', 'cancelled'):
            return j
        time.sleep(0.01)
    raise AssertionError('job did not finish')


def test_job_manager_cancel():
    bus = RecordingBus()
    jm = JobManager(bus)
    one = jm.start('thing', 'one arg', lambda log: log('hi', progress=50) or 42)
    assert one['cancellable'] is False
    assert _wait(jm, one['id'])['result'] == 42

    got = {}

    def two(log, ev):
        got['ev'] = ev
        while not ev.wait(0.01):
            pass
        raise JobCancelled('stopped')

    job = jm.start('engine_x', 'two args', two)
    assert job['cancellable'] is True
    time.sleep(0.05)
    out = jm.cancel(job['id'])
    assert out['message'] == 'Cancelling…'
    j = _wait(jm, job['id'])
    assert (j['status'], j['message'], j['error']) == ('cancelled', 'Cancelled', None) and j['finished']
    assert isinstance(got['ev'], threading.Event)
    assert any(e == 'hub_changed' and d.get('status') == 'cancelled' for e, d in bus.events)
    with pytest.raises(JobNotCancellable):
        jm.cancel(job['id'])  # finished
    with pytest.raises(JobNotCancellable):
        jm.cancel(one['id'])
    assert jm.cancel('job_nope') is None

    def keyword(log, *, cancel_event=None):  # returning early when cancelled counts as cancelled too
        cancel_event.wait(5)
        return 'partial'

    k = jm.start('thing', 'keyword', keyword)
    time.sleep(0.03)
    jm.cancel(k['id'])
    assert _wait(jm, k['id'])['status'] == 'cancelled'

    def other_error(log, ev):  # raising anything once cancelled is a cancellation, not a failure
        ev.wait(5)
        raise RuntimeError('broken pipe')

    o = jm.start('thing', 'other', other_error)
    time.sleep(0.03)
    jm.cancel(o['id'])
    assert _wait(jm, o['id'])['status'] == 'cancelled'

    def blocking(log, progress=None):  # a second parameter with a default is not a cancel event
        assert progress is None
        time.sleep(0.2)

    b = jm.start('thing', 'not cancellable', blocking)
    assert b['cancellable'] is False
    with pytest.raises(JobNotCancellable):
        jm.cancel(b['id'])
    assert _wait(jm, b['id'])['status'] == 'done'

    f = jm.start('engine_y', 'fails', lambda log: (_ for _ in ()).throw(SystemExit('nope')))
    assert _wait(jm, f['id'])['status'] == 'failed'
    assert any(e == 'hub_changed' and d.get('job_id') == f['id'] for e, d in bus.events)  # pages refresh on failure too
    assert jm._cancel_events == {}  # nothing kept once jobs end


def test_cancel_route(env):
    app = create_app()
    tc = TestClient(app)
    jm = app.state.jobs
    job = jm.start('thing', 'waits', lambda log, ev: ev.wait(5))
    plain = jm.start('thing', 'quick', lambda log: 1)
    _wait(jm, plain['id'])
    assert tc.post('/api/jobs/job_unknown/cancel').status_code == 404
    assert tc.post(f'/api/jobs/{plain["id"]}/cancel').status_code == 409
    r = tc.post(f'/api/jobs/{job["id"]}/cancel')
    assert r.status_code == 200 and r.json()['ok'] and r.json()['job']['id'] == job['id']
    assert _wait(jm, job['id'])['status'] == 'cancelled'
    assert tc.post(f'/api/jobs/{job["id"]}/cancel').status_code == 409


def test_run_cancellable_stops_the_command(tmp_path):
    ev = threading.Event()
    lines = []

    def log(m, progress=None):
        lines.append(m)
        if m == 'started':  # cancelled while the command is busy and silent
            ev.set()

    script = 'import time; print("started", flush=True); time.sleep(30)'
    t0 = time.time()
    with pytest.raises(JobCancelled):
        engine_ops._run_cancellable([sys.executable, '-c', script], log, ev)
    assert time.time() - t0 < 10 and 'started' in lines
    with pytest.raises(SystemExit, match='exit 3'):
        engine_ops._run_cancellable([sys.executable, '-c', 'raise SystemExit(3)'], lambda m, progress=None: None)
    ticks = []
    engine_ops._run_cancellable(
        [sys.executable, '-c', 'import time; time.sleep(0.6)'], lambda m, progress=None: None, tick=lambda: ticks.append(1)
    )
    assert ticks  # called while it ran
    engine_ops._run_stream([sys.executable, '-c', 'print("ok")'], lambda m, progress=None: lines.append(m))
    assert lines[-1] == 'ok'


# --- Download & Install -----------------------------------------------------------------------------------------------

TONE_TOML = """
name = "tone"
title = "Tone"
adapter = "adapter:Tone"
provider_type = "local"
[runtime]
kind = "python"
packages = []
[models]
[[models.files]]
file = "tone-a.bin"
size = "{size_a} B"
url = "{url_a}"
sha256 = "{sha_a}"
[[models.files]]
file = "tone-b.bin"
url = "{url_b}"
"""


def _tone_engine(env, a=b'A' * 3_000_000, b=b'B' * 1000):
    srv = env['tmp'] / 'server'
    _write(srv / 'a.bin', a)
    _write(srv / 'b.bin', b)
    d = env['home'] / 'engines' / 'tone'
    toml = TONE_TOML.format(
        size_a=len(a), url_a=(srv / 'a.bin').as_uri(), sha_a=hashlib.sha256(a).hexdigest(), url_b=(srv / 'b.bin').as_uri()
    )
    _write(d / 'engine.toml', textwrap.dedent(toml).encode())
    _write(d / 'adapter.py', b'')
    _write(d / 'venv' / 'bin' / 'python', b'')
    specs._cache.clear()
    return d


def test_setup_route_checks(env):
    tc = TestClient(create_app())
    assert tc.post('/api/hub/engines/piper/setup', json={'confirm': False}).status_code == 400
    assert tc.post('/api/hub/engines/piper/setup', json={}).status_code == 400
    assert tc.post('/api/hub/engines/no-such-engine/setup', json={'confirm': True}).status_code == 404
    assert tc.post('/api/hub/engines/gemini-tts/setup', json={'confirm': True}).status_code == 400


def test_setup_downloads_plain_files_into_the_store(env):
    _tone_engine(env)
    tc = TestClient(create_app())
    r = tc.post('/api/hub/engines/tone/setup', json={'confirm': True})
    assert r.status_code == 200 and r.json()['kind'] == 'engine_setup' and r.json()['cancellable']
    job = _wait_job(tc, r.json()['id'])
    assert job['status'] == 'done', job
    central = env['home'] / 'models' / 'tone'
    assert job['progress'] == 100 and job['message'] == 'Tone is ready.'
    assert job['result'] == {'engine': 'tone', 'installed': False, 'downloaded': 2, 'weights_path': str(central)}
    assert (central / 'tone-a.bin').stat().st_size == 3_000_000 and (central / 'tone-b.bin').exists()
    assert not any(n.endswith('.part') for n in os.listdir(central))
    assert any(m.startswith('tone-a.bin: ') and m.endswith(' / 3.0 MB') for m in job['logs'])
    hub = {e['name']: e for e in tc.get('/api/hub/engines').json()['engines']}
    assert hub['tone']['models_ready'] and hub['tone']['weights_location'] == 'central'

    # again: nothing to download
    job = _wait_job(tc, tc.post('/api/hub/engines/tone/setup', json={'confirm': True}).json()['id'])
    assert job['status'] == 'done' and job['result']['downloaded'] == 0


def test_setup_rejects_a_wrong_checksum(env):
    _tone_engine(env)
    _write(env['tmp'] / 'server' / 'a.bin', b'evil')
    tc = TestClient(create_app())
    job = _wait_job(tc, tc.post('/api/hub/engines/tone/setup', json={'confirm': True}).json()['id'])
    assert job['status'] == 'failed' and 'checksum' in job['error']
    assert os.listdir(env['home'] / 'models' / 'tone') == []


class SlowResponse:
    """A download that never ends by itself: one small chunk every 50 ms."""

    def __init__(self, started):
        self.headers = {'Content-Length': str(10**9)}
        self.started = started

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        if self.started.is_set():
            time.sleep(0.05)
        self.started.set()
        return b'\0' * n


def test_setup_cancel_mid_download(env, monkeypatch):
    _tone_engine(env)
    started = threading.Event()
    monkeypatch.setattr(models, 'CHUNK', 1024)
    monkeypatch.setattr(models.urllib.request, 'urlopen', lambda url, timeout: SlowResponse(started))
    tc = TestClient(create_app())
    job = tc.post('/api/hub/engines/tone/setup', json={'confirm': True}).json()
    assert started.wait(5)
    assert tc.post('/api/hub/engines/tone/setup', json={'confirm': True}).status_code == 409  # already running
    # nothing is deleted under a running download
    assert tc.delete('/api/hub/engines/tone/weights').status_code == 409
    assert tc.delete('/api/hub/engines/tone?include_weights=true').status_code == 409
    r = tc.post(f'/api/jobs/{job["id"]}/cancel')
    assert r.status_code == 200 and r.json()['job']['message'] == 'Cancelling…'
    done = _wait_job(tc, job['id'])
    assert (done['status'], done['message'], done['error']) == ('cancelled', 'Cancelled', None)
    central = env['home'] / 'models' / 'tone'
    assert os.listdir(central) == []  # no .part left, nothing half-written
    assert tc.post(f'/api/jobs/{job["id"]}/cancel').status_code == 409


def test_download_file_cancel_and_progress(tmp_path):
    src = _write(tmp_path / 'src.bin', b'z' * (3 << 20))
    seen = []
    n = models.download_file(src.as_uri(), str(tmp_path / 'out.bin'), on_progress=lambda d, t: seen.append((d, t)))
    assert n == 3 << 20 and seen[0] == (0, 3 << 20) and seen[-1] == (3 << 20, 3 << 20)
    ev = threading.Event()
    ev.set()
    with pytest.raises(models.DownloadCancelled):
        models.download_file(src.as_uri(), str(tmp_path / 'never.bin'), cancel_event=ev)
    assert not (tmp_path / 'never.bin').exists() and not (tmp_path / 'never.bin.part').exists()


def _fake_uv(monkeypatch, fail_on=None, cancel_on=None):
    cmds = []

    def run(cmd, log, cancel_event=None, step_progress=None, on_line=None, **kw):
        cmds.append(cmd[1:3])
        log('$ ' + ' '.join(cmd), progress=step_progress)
        if cmd[1] == 'venv':
            _write(os.path.join(cmd[-1], 'bin', 'python'), b'')
        if on_line:
            on_line('Installed 3 packages')
        if cmd[1:3] == fail_on:
            raise SystemExit('uv failed')
        if cmd[1:3] == cancel_on:
            assert cancel_event is not None
            raise JobCancelled('cancelled')

    monkeypatch.setattr(engine_ops, '_run_cancellable', run)
    monkeypatch.setattr(manage, '_uv', lambda: 'uv')
    monkeypatch.setattr(manage, 'engine_source', lambda: '/engine-src')
    return cmds


def test_setup_installs_the_environment_then_weights(env, monkeypatch):
    cmds = _fake_uv(monkeypatch)
    _piper_files(env['home'] / 'models' / 'piper')  # already downloaded: only the environment is made
    tc = TestClient(create_app())
    job = _wait_job(tc, tc.post('/api/hub/engines/piper/setup', json={'confirm': True}).json()['id'])
    assert job['status'] == 'done', job
    assert cmds == [['venv', '--quiet'], ['pip', 'sync'], ['pip', 'install']]  # exactly its lock, then tts-takes-engine
    assert job['result']['installed'] is True and job['result']['downloaded'] == 0
    target = env['home'] / 'engines' / 'piper'
    assert (target / 'engine.toml').exists() and (target / 'adapter.py').exists()
    assert not (target / '__pycache__').exists()
    hub = {e['name']: e for e in tc.get('/api/hub/engines').json()['engines']}
    assert hub['piper']['installed'] and hub['piper']['models_ready']


def test_catalog_engines_install_exactly_their_lock(env, monkeypatch):
    """A catalog engine's packages come from its lock: exact versions, every file checked against its SHA-256, wheels
    only (no package's build script runs), nothing the lock does not name; never the loose names in `packages`."""
    full = []

    def run(cmd, log, cancel_event=None, step_progress=None, on_line=None, **kw):
        full.append(list(cmd))
        if cmd[1] == 'venv':
            _write(os.path.join(cmd[-1], 'bin', 'python'), b'')

    monkeypatch.setattr(engine_ops, '_run_cancellable', run)
    monkeypatch.setattr(manage, '_uv', lambda: 'uv')
    monkeypatch.setattr(manage, 'engine_source', lambda: '/engine-src')
    _piper_files(env['home'] / 'models' / 'piper')
    tc = TestClient(create_app())
    target = env['home'] / 'engines' / 'piper'

    def check(commands):
        locked, engine = commands
        assert locked[:3] == ['uv', 'pip', 'sync'] and '--require-hashes' in locked  # sync: what it does not name goes
        assert locked[locked.index('--only-binary') + 1] == ':all:'
        assert locked[-1] == str(target / 'requirements.lock') and (target / 'requirements.lock').is_file()
        assert engine[-2:] == ['-e', '/engine-src'] and {'--no-deps', '--no-build-isolation'} <= set(engine)
        assert not any('piper-tts' in arg for cmd in commands for arg in cmd)

    job = _wait_job(tc, tc.post('/api/hub/engines/piper/setup', json={'confirm': True}).json()['id'])
    assert job['status'] == 'done', job
    assert full[0][1] == 'venv'
    check(full[1:])
    full.clear()  # an update installs the same lock again, never "the newest allowed"
    job = _wait_job(tc, tc.post('/api/hub/engines/piper/update').json()['id'])
    assert job['status'] == 'done', job
    check(full)
    assert not any('--upgrade' in cmd for cmd in full)


def test_a_lock_file_must_be_in_the_engine_folder(env):
    spec = specs.read(specs.catalog_folder('kokoro'))
    assert manage.lock_file(spec) == os.path.join(specs.catalog_folder('kokoro'), 'requirements.lock')
    for bad in ('../piper/requirements.lock', '/etc/passwd'):
        spec.runtime['lock'] = bad
        with pytest.raises(SystemExit, match='in the engine folder'):
            manage.lock_file(spec)
    spec.runtime['lock'] = 'gone.lock'
    with pytest.raises(SystemExit, match='lock file .* is missing'):
        manage.install_commands('uv', 'python', spec)
    del spec.runtime['lock']  # an engine you wrote, without one: its packages as they resolve
    (cmd,) = manage.install_commands('uv', 'python', spec, upgrade=True)
    assert '--upgrade' in cmd and cmd[-1] == 'kokoro-onnx==0.6.1' and '--require-hashes' not in cmd


def test_setup_cleans_up_a_failed_or_cancelled_install(env, monkeypatch):
    tc = TestClient(create_app())
    target = env['home'] / 'engines' / 'piper'
    _fake_uv(monkeypatch, fail_on=['pip', 'sync'])
    job = _wait_job(tc, tc.post('/api/hub/engines/piper/setup', json={'confirm': True}).json()['id'])
    assert job['status'] == 'failed' and 'uv failed' in job['error']
    assert not target.exists()  # a half-made engine is not left behind

    _fake_uv(monkeypatch, cancel_on=['pip', 'sync'])
    job = _wait_job(tc, tc.post('/api/hub/engines/piper/setup', json={'confirm': True}).json()['id'])
    assert job['status'] == 'cancelled'
    assert not target.exists()

    # an engine whose description is there but whose environment is missing: the folder is reused, only the venv goes
    _write(target / 'engine.toml', open(os.path.join(specs.catalog_folder('piper'), 'engine.toml'), 'rb').read())
    _write(target / 'adapter.py', b'# my edits\n')
    _fake_uv(monkeypatch, fail_on=['pip', 'install'])
    job = _wait_job(tc, tc.post('/api/hub/engines/piper/setup', json={'confirm': True}).json()['id'])
    assert job['status'] == 'failed'
    assert (target / 'adapter.py').read_bytes() == b'# my edits\n' and not (target / 'venv').exists()


QWEN_FILES = {
    'config.json': b'{"model_type": "qwen3_tts"}',  # first: what tells a whole model, so it must wait for the rest
    'model.safetensors': b'w' * 3_000_000,
    'speech_tokenizer/model.safetensors': b's' * 200_000,
    'speech_tokenizer/config.json': b'{}',
}


def test_setup_downloads_a_hugging_face_model_into_the_store(env, fake_hf_hub, monkeypatch):
    """Model Hub downloads in tts-takes itself, the commit the description pins, every file checked against the hash
    Hugging Face lists for it; nothing of the engine's environment runs (it has no internet; see offline.py)."""
    monkeypatch.setattr(engine_ops, 'engine_python', lambda project, name: sys.executable)  # its environment is there
    q = specs.find('qwen3-tts')
    dest, repo = q.hf_local_dir(), q.models['hf_repo']
    fake_hf_hub.add(repo, q.models['revision'], QWEN_FILES)
    tc = TestClient(create_app())
    job = _wait_job(tc, tc.post('/api/hub/engines/qwen3-tts/setup', json={'confirm': True}).json()['id'], timeout=30)
    assert job['status'] == 'done', job
    assert job['result'] == {'engine': 'qwen3-tts', 'installed': False, 'downloaded': repo, 'weights_path': dest}
    for path, data in QWEN_FILES.items():  # a pinned full snapshot, in place
        assert open(os.path.join(dest, *path.split('/')), 'rb').read() == data
    assert not os.path.exists(os.path.join(dest, models.STAGE))
    assert fake_hf_hub.served[0] == f'/api/models/{repo}/revision/{q.models["revision"]}'
    assert all(f'/resolve/{q.models["revision"]}/' in p or p == '/cdn' for p in fake_hf_hub.served[1:])
    total = f'{sum(map(len, QWEN_FILES.values())) / 1e6:.0f}'
    assert any(m.startswith(f'Downloading {repo}: ') and m.endswith(f' / ~{total} MB') for m in job['logs']), job['logs']
    assert job['progress'] == 100
    hub = {e['name']: e for e in tc.get('/api/hub/engines').json()['engines']}
    assert hub['qwen3-tts']['models_ready'] and hub['qwen3-tts']['model_dir'] == dest
    assert hub['qwen3-tts']['weights_location'] == 'central'

    # a file that does not match Hugging Face's hash for the commit is refused, and nothing is in place
    shutil.rmtree(dest)
    fake_hf_hub.tamper['model.safetensors'] = b'x' * 3_000_000
    job = _wait_job(tc, tc.post('/api/hub/engines/qwen3-tts/setup', json={'confirm': True}).json()['id'], timeout=30)
    assert job['status'] == 'failed' and 'checksum does not match' in job['error'], job
    assert not os.path.exists(os.path.join(dest, 'config.json'))  # Model Hub does not take it for a whole model
    engine_ops.invalidate_hub_cache()
    hub = {e['name']: e for e in tc.get('/api/hub/engines').json()['engines']}
    assert not hub['qwen3-tts']['models_ready']


def test_setup_cancel_hugging_face_download(env, fake_hf_hub, monkeypatch):
    monkeypatch.setattr(engine_ops, 'engine_python', lambda project, name: sys.executable)  # its environment is there
    q = specs.find('qwen3-tts')
    dest = q.hf_local_dir()
    fake_hf_hub.add(q.models['hf_repo'], q.models['revision'], QWEN_FILES)
    fake_hf_hub.slow = 0.2
    tc = TestClient(create_app())
    job = tc.post('/api/hub/engines/qwen3-tts/setup', json={'confirm': True}).json()
    stage = os.path.join(dest, models.STAGE)
    t0 = time.time()
    while not any(n.endswith('.part') for n in (os.listdir(stage) if os.path.isdir(stage) else [])):
        assert time.time() - t0 < 15
        time.sleep(0.05)
    time.sleep(0.3)
    assert tc.post(f'/api/jobs/{job["id"]}/cancel').status_code == 200
    done = _wait_job(tc, job['id'], timeout=15)
    assert done['status'] == 'cancelled', done
    assert not os.path.exists(dest) and not os.path.exists(q.central_model_dir())  # nothing half-downloaded is kept


def test_old_download_endpoint_uses_the_store(env, fake_hf_hub):
    c = specs.find('chatterbox')
    fake_hf_hub.add(c.models['hf_repo'], c.models['revision'], {'config.json': b'{}'})
    tc = TestClient(create_app())
    job = _wait_job(tc, tc.post('/api/hub/engines/chatterbox/download', json={'confirm': True}).json()['id'], timeout=30)
    # that commit (in this fake) has a config.json but not Chatterbox's weights: nothing is downloaded, it says so
    assert job['status'] == 'failed' and 've.safetensors' in job['error']
    assert fake_hf_hub.served == [f'/api/models/{c.models["hf_repo"]}/revision/{c.models["revision"]}']

    _tone_engine(env)
    job = _wait_job(tc, tc.post('/api/hub/engines/tone/download', json={'confirm': True}).json()['id'])
    assert job['status'] == 'done' and job['result']['downloaded'] == 2 and job['cancellable']
    assert (env['home'] / 'models' / 'tone' / 'tone-a.bin').exists()


# --- freeing space ----------------------------------------------------------------------------------------------------


def test_delete_weights_central_and_legacy(env):
    central = env['home'] / 'models' / 'kokoro'
    legacy = env['tmp'] / 'cache' / 'tts-takes' / 'kokoro'
    _kokoro_files(central)
    _kokoro_files(legacy)
    _fake_installed(env['home'], 'kokoro')
    tc = TestClient(create_app())
    before = {e['name']: e for e in tc.get('/api/hub/engines').json()['engines']}['kokoro']
    assert before['weights_location'] == 'central'
    r = tc.delete('/api/hub/engines/kokoro/weights')
    assert r.status_code == 200, r.text
    body = r.json()
    assert body['ok'] and set(body['removed']) == {str(central), str(legacy)} and body['kept'] == []
    assert body['freed_bytes'] > 0 and not central.exists() and not legacy.exists()
    assert env['stopped'] == ['kokoro']  # its process goes first
    after = {e['name']: e for e in tc.get('/api/hub/engines').json()['engines']}['kokoro']
    assert after['weights_location'] == 'none' and not after['models_ready']  # the hub's cache was dropped
    assert (env['home'] / 'engines' / 'kokoro' / 'venv').exists()  # the environment stays


def test_delete_weights_keeps_your_folder_and_the_hf_cache(env, monkeypatch):
    mine = env['tmp'] / 'my-kokoro'
    _kokoro_files(mine)
    monkeypatch.setenv('TTS_TAKES_KOKORO_DIR', str(mine))
    tc = TestClient(create_app())
    body = tc.delete('/api/hub/engines/kokoro/weights').json()
    assert body['removed'] == [] and body['kept'][0]['path'] == str(mine) and 'TTS_TAKES_KOKORO_DIR' in body['kept'][0]['reason']
    assert (mine / 'kokoro-v1.0.onnx').exists()

    repo_dir = _chatterbox_hf_cache(env)
    _write(env['home'] / 'models' / 'chatterbox' / 'ResembleAI--chatterbox' / 'config.json')
    body = tc.delete('/api/hub/engines/chatterbox/weights').json()
    assert body['removed'] == [str(env['home'] / 'models' / 'chatterbox')]
    assert body['kept'] == [{'path': str(repo_dir), 'reason': 'shared Hugging Face cache; pass include_legacy_hf=true to delete'}]
    assert repo_dir.exists()
    body = tc.delete('/api/hub/engines/chatterbox/weights?include_legacy_hf=true').json()
    assert body['removed'] == [str(repo_dir)] and not repo_dir.exists()
    assert (env['tmp'] / 'hf' / 'hub').exists()  # only the model's folder, never the cache itself

    assert tc.delete('/api/hub/engines/no-such-engine/weights').status_code == 404
    assert tc.delete('/api/hub/engines/gemini-tts/weights').status_code == 400


def test_delete_weights_stays_inside_its_roots(env, tmp_path):
    # a legacy folder that is not ~/.cache/tts-takes/<engine>, and a store folder that leads elsewhere: both kept
    d = env['home'] / 'engines' / 'foo'
    _write(
        d / 'engine.toml',
        b'name = "foo"\nadapter = "adapter:Foo"\n[models]\ndefault_dir = "~/.cache/elsewhere/foo"\n'
        b'[[models.files]]\nfile = "f.bin"\nurl = "file:///nonexistent"\n',
    )
    specs._cache.clear()
    other = env['tmp'] / 'cache' / 'elsewhere' / 'foo'
    _write(other / 'f.bin')
    outside = tmp_path / 'outside'
    _write(outside / 'f.bin')
    os.makedirs(env['home'] / 'models', exist_ok=True)
    os.symlink(outside, env['home'] / 'models' / 'foo')
    res = engine_ops.delete_engine_weights('foo')
    assert res['removed'] == [] and res['freed_bytes'] == 0
    assert {k['path'] for k in res['kept']} == {str(env['home'] / 'models' / 'foo'), str(other)}
    assert (outside / 'f.bin').exists() and (other / 'f.bin').exists()


def test_remove_engine_with_weights(env):
    tc = TestClient(create_app())
    assert tc.delete('/api/hub/engines/piper').status_code == 400  # not installed, without weights: as before
    target = _fake_installed(env['home'], 'piper', with_toml=True)
    _piper_files(env['home'] / 'models' / 'piper')
    r = tc.delete('/api/hub/engines/piper?include_weights=true')
    assert r.status_code == 200, r.text
    body = r.json()
    assert body['ok'] and body['venv_removed'] is True
    assert body['weights']['removed'] == [str(env['home'] / 'models' / 'piper')] and body['weights']['freed_bytes'] > 0
    assert not target.exists() and not (env['home'] / 'models' / 'piper').exists()

    _piper_files(env['home'] / 'models' / 'piper')  # not installed: only its weights to delete, not an error
    body = tc.delete('/api/hub/engines/piper?include_weights=true').json()
    assert body['venv_removed'] is False and body['weights']['removed']

    # uninstall with opt-in shared Hugging Face cache deletion removes both venv and HF cache in one call
    cb_target = _fake_installed(env['home'], 'chatterbox', with_toml=True)
    cb_hf = _chatterbox_hf_cache(env)
    body = tc.delete('/api/hub/engines/chatterbox?include_weights=true&include_legacy_hf=true').json()
    assert body['ok'] and body['venv_removed'] is True and body['weights']['removed'] == [str(cb_hf)]
    assert not cb_target.exists() and not cb_hf.exists()

    assert tc.delete('/api/hub/engines/nope?include_weights=true').status_code == 404
    assert tc.delete('/api/hub/engines/gemini-tts?include_weights=true').status_code == 400


# --- the models folder preference -------------------------------------------------------------------------------------


def test_models_dir_preference_route(env):
    tc = TestClient(create_app())
    target = env['tmp'] / 'big-disk' / 'models'
    r = tc.patch('/api/preferences', json={'models_dir': str(target)})
    assert r.status_code == 200 and r.json()['models_dir'] == str(target)
    assert target.is_dir() and specs.models_root() == str(target)
    assert tc.get('/api/hub/engines').json()['models_root'] == str(target)
    assert tc.get('/api/hub/storage').json()['models_root'] == str(target)
    assert specs.find('piper').download_dir() == str(target / 'piper')

    assert tc.patch('/api/preferences', json={'models_dir': 'relative/path'}).status_code == 400
    _write(env['tmp'] / 'a-file')
    assert tc.patch('/api/preferences', json={'models_dir': str(env['tmp'] / 'a-file')}).status_code == 400
    assert tc.patch('/api/preferences', json={'models_dir': 42}).status_code == 400
    assert specs.models_root() == str(target)  # unchanged by the rejected ones

    r = tc.patch('/api/preferences', json={'models_dir': None})
    assert r.status_code == 200 and r.json()['models_dir'] is None
    assert specs.models_root() == str(env['home'] / 'models')
    tc.patch('/api/preferences', json={'models_dir': str(target)})
    assert tc.patch('/api/preferences', json={'models_dir': '  '}).json()['models_dir'] is None
    assert specs.models_root() == str(env['home'] / 'models')
    # the storage summary makes the default folder, so "Open in Finder" works before anything is downloaded
    shutil.rmtree(env['home'] / 'models', ignore_errors=True)
    assert tc.get('/api/hub/storage').status_code == 200 and (env['home'] / 'models').is_dir()
    assert tc.patch('/api/preferences', json={'theme': 'light'}).json()['theme'] == 'light'  # others as before


# --- engine recipes: piper, qwen3-tts, and the kokoro / chatterbox adapters ---

QWEN_REPO = 'mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-4bit'
QWEN_DESIGN = 'mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-4bit'
QWEN_SMALL = 'mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-bf16'
QWEN_TORCH_SMALL = 'Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice'
QWEN_TORCH_LARGE = 'Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice'
QWEN_TORCH_DESIGN = 'Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign'
PIPER_FILES = [
    'tr_TR-dfki-medium.onnx',
    'tr_TR-dfki-medium.onnx.json',
    'en_US-lessac-medium.onnx',
    'en_US-lessac-medium.onnx.json',
]


@pytest.fixture
def store(tmp_path, monkeypatch):
    """A fresh tts-takes home: nothing downloaded, no models folder chosen, no engine folder named."""
    monkeypatch.setenv('TTS_TAKES_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TTS_TAKES_SECRET_BACKEND', 'file')
    monkeypatch.setenv('PYTORCH_ENABLE_MPS_FALLBACK', '1')  # the chatterbox adapter sets it; keep it from leaking
    for var in (
        'TTS_TAKES_MODELS_DIR',
        'TTS_TAKES_PIPER_DIR',
        'TTS_TAKES_QWEN3_TTS_DIR',
        'TTS_TAKES_KOKORO_DIR',
        'TTS_TAKES_CHATTERBOX_DIR',
        'XDG_CACHE_HOME',
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.syspath_prepend(ENGINE_SRC)
    specs._cache.clear()
    return tmp_path


def _adapter(name):
    """The adapter module of a catalog engine in this source tree (not a copy installed earlier), loaded by path."""
    folder = specs.catalog_folder(name)
    path = os.path.join(folder, 'adapter.py')
    mod_spec = importlib.util.spec_from_file_location(f'{name.replace("-", "_")}_adapter_under_test', path)
    mod = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(mod)
    return mod


def _engine(mod, cls, name, options=None):
    e = getattr(mod, cls)(options or {})
    e.spec = specs.read(specs.catalog_folder(name)).data
    return e


def _module(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    return m


def _pcm(n, value):
    return (np.full(n, value) * 32767).astype('<i2').tobytes()


# ---------------------------------------------------------------- descriptions


def test_piper_and_qwen3_descriptions(store, monkeypatch):
    assert specs.known()[:5] == ['kokoro', 'chatterbox', 'piper', 'qwen3-tts', 'gemini-tts']
    assert not {p['name'] for p in specs.registry_previews()} & {'piper-tts', 'qwen3-tts-mlx'}

    p = specs.find('piper')
    assert (p.title, p.adapter, p.provider_type) == ('Piper TTS (ONNX)', 'adapter:PiperEngine', 'local')
    assert os.path.exists(os.path.join(p.folder, 'adapter.py'))
    assert p.languages == ['tr-TR', 'en-US', 'en-GB'] and 'GPL-3.0' in p.license
    assert p.specs['turkish'] == 'native' and p.specs['ram_min_gb'] == 1 and p.specs['cloning'] is False
    assert p.defaults == {
        'voice': 'tr_TR-dfki-medium',
        'speed': 1.0,
        'noise_scale': 0.667,
        'noise_w': 0.8,
        'sentence_silence': 0.2,
    }
    assert list(p.controls) == ['voice', 'speed', 'sentence_silence', 'noise_scale', 'noise_w']
    assert (p.controls['speed']['min'], p.controls['speed']['max']) == (0.5, 1.8)
    assert (p.deterministic, p.timed, p.phonemes, p.voices, p.style_prompt) == (True, False, False, 'list', False)
    assert p.runtime == {
        'kind': 'python',
        'python': '3.11',
        'packages': ['piper-tts>=1.2.0'],
        'lock': 'requirements.lock',
        'module': 'piper',
    }
    files = p.model_files()
    assert [f['file'] for f in files] == PIPER_FILES
    base = 'https://huggingface.co/rhasspy/piper-voices/resolve/58a8b9408e89ae616f72cdef2df05ebce43aa58d/'
    assert all(len(bytes.fromhex(f['sha256'])) == 32 for f in files)
    assert all(f['url'].startswith(base) and f['url'].endswith('/' + f['file']) for f in files)
    assert [models._url(p, f) for f in files] == [f['url'] for f in files]

    # Apple Silicon -> MLX recipe
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr('platform.machine', lambda: 'arm64')
    specs._cache.clear()
    q = specs.find('qwen3-tts')
    assert (q.title, q.adapter, q.provider_type) == ('Qwen3-TTS (MLX)', 'adapter:Qwen3TTSEngine', 'local')
    assert 'Apple Silicon' in q.about and q.license.startswith('Apache-2.0')
    assert q.specs['turkish'] == 'experimental' and q.specs['style_prompt'] is True
    assert q.defaults == {'model': QWEN_REPO, 'voice': 'Ryan', 'language': 'Auto', 'style_prompt': '', 'speed': 1.0}
    assert list(q.controls) == ['model', 'voice', 'language', 'style_prompt', 'speed']
    assert q.controls['model']['options'] == [QWEN_REPO, QWEN_SMALL, QWEN_REPO.replace('4bit', '8bit'), QWEN_DESIGN]
    assert q.controls['language']['options'][0] == 'Auto' and q.controls['style_prompt']['kind'] == 'text'
    assert (q.deterministic, q.timed, q.phonemes, q.voices, q.style_prompt) == (False, False, False, 'list', True)
    assert q.runtime['packages'] == ['mlx-audio>=0.2.0'] and q.runtime['module'] == 'mlx_audio'
    assert q.runtime['lock'] == 'requirements-apple-silicon.lock'
    assert q.model_files() == []  # a whole Hugging Face snapshot, not plain downloads
    assert q.models['hf_repo'] == QWEN_REPO and q.models['files'] == ['config.json']

    # Linux -> official PyTorch qwen-tts recipe
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr('platform.machine', lambda: 'x86_64')
    specs._cache.clear()
    ql = specs.find('qwen3-tts')
    assert (ql.title, ql.adapter, ql.provider_type) == ('Qwen3-TTS (PyTorch)', 'adapter:Qwen3TTSEngine', 'local')
    assert 'PyTorch' in ql.about and ql.license.startswith('Apache-2.0')
    assert ql.defaults['model'] == QWEN_TORCH_SMALL
    assert ql.controls['model']['options'] == [QWEN_TORCH_SMALL, QWEN_TORCH_LARGE, QWEN_TORCH_DESIGN]
    assert ql.runtime['packages'] == ['qwen-tts'] and ql.runtime['module'] == 'qwen_tts'
    assert ql.runtime['lock'] == 'requirements.lock'
    assert not ql.runtime.get('requires_apple_silicon')
    assert ql.models['hf_repo'] == QWEN_TORCH_SMALL and ql.models['files'] == ['config.json']


def test_store_folders_match_between_host_and_adapters(store, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr('platform.machine', lambda: 'arm64')
    specs._cache.clear()
    p, q = specs.find('piper'), specs.find('qwen3-tts')
    piper = _engine(_adapter('piper'), 'PiperEngine', 'piper')
    qwen = _engine(_adapter('qwen3-tts'), 'Qwen3TTSEngine', 'qwen3-tts')
    home_models = os.path.join(str(store), 'home', 'models')
    # piper's default folder is the central store's own, so it is used even before anything is downloaded
    assert p.model_dir() == p.download_dir() == os.path.join(home_models, 'piper') == piper.model_dir()
    assert q.hf_local_dir() == os.path.join(home_models, 'qwen3-tts', 'mlx-community--Qwen3-TTS-12Hz-1.7B-CustomVoice-4bit')
    assert qwen.local_dir(QWEN_REPO) == q.hf_local_dir()

    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', '/x')  # what tts-takes gives every engine process
    assert p.model_dir() == '/x/piper' == piper.model_dir()
    assert q.hf_local_dir() == '/x/qwen3-tts/mlx-community--Qwen3-TTS-12Hz-1.7B-CustomVoice-4bit' == qwen.local_dir(QWEN_REPO)
    assert (
        qwen.local_dir(QWEN_DESIGN)
        == q.hf_local_dir(QWEN_DESIGN)
        == '/x/qwen3-tts/mlx-community--Qwen3-TTS-12Hz-1.7B-VoiceDesign-4bit'
    )

    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr('platform.machine', lambda: 'x86_64')
    specs._cache.clear()
    ql = specs.find('qwen3-tts')
    assert ql.hf_local_dir() == '/x/qwen3-tts/Qwen--Qwen3-TTS-12Hz-0.6B-CustomVoice' == qwen.local_dir(QWEN_TORCH_SMALL)

    monkeypatch.setenv('TTS_TAKES_PIPER_DIR', str(store / 'mine'))  # a folder the user named wins
    assert p.model_dir() == str(store / 'mine') == piper.model_dir()
    assert _engine(_adapter('piper'), 'PiperEngine', 'piper', {'model_dir': '/cfg'}).model_dir() == '/cfg'


# ---------------------------------------------------------------- piper


def _voice_files(d, *names):
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / f'{n}.onnx').write_bytes(b'')
        (d / f'{n}.onnx.json').write_text('{}')


def _modern_piper(calls, rate=22050, stream=True):
    """piper-tts 1.3+: SynthesisConfig, synthesize_wav(), and a streaming synthesize() giving one chunk per sentence."""

    class SynthesisConfig:
        def __init__(self, speaker_id=None, length_scale=None, noise_scale=None, noise_w_scale=None, normalize_audio=True):
            self.length_scale, self.noise_scale, self.noise_w_scale = length_scale, noise_scale, noise_w_scale

    class PiperVoice:
        def __init__(self, path):
            self.path = path
            self.config = types.SimpleNamespace(sample_rate=rate)

        @staticmethod
        def load(model_path, config_path=None, use_cuda=False):
            calls['load'].append((model_path, config_path))
            return PiperVoice(model_path)

        def synthesize_wav(self, text, wav_file, syn_config=None):
            calls['wav'].append(syn_config)
            wav_file.setframerate(rate)
            wav_file.setsampwidth(2)
            wav_file.setnchannels(1)
            wav_file.writeframes(_pcm(1200, 0.5))

    if stream:

        def synthesize(self, text, syn_config=None, include_alignments=False):
            calls['stream'].append(syn_config)
            for _ in text.split('. '):
                yield types.SimpleNamespace(audio_float_array=np.full(1000, 0.25, np.float32), sample_rate=rate)

        PiperVoice.synthesize = synthesize
    return _module('piper', PiperVoice=PiperVoice, SynthesisConfig=SynthesisConfig)


def _legacy_piper(calls, rate=16000, name='piper'):
    """piper-tts 1.2: synthesize(text, wav_file, ...) with the settings as keyword arguments, and no SynthesisConfig."""

    class PiperVoice:
        def __init__(self):
            self.config = types.SimpleNamespace(sample_rate=rate)

        @staticmethod
        def load(model_path, config_path=None, use_cuda=False):
            calls['load'].append((model_path, config_path))
            return PiperVoice()

        def synthesize(
            self, text, wav_file, speaker_id=None, length_scale=None, noise_scale=None, noise_w=None, sentence_silence=0.0
        ):
            calls['synth'].append(
                {
                    'length_scale': length_scale,
                    'noise_scale': noise_scale,
                    'noise_w': noise_w,
                    'sentence_silence': sentence_silence,
                }
            )
            wav_file.writeframes(_pcm(800, -0.25))  # leaves the wav format to the caller

    return _module(name, PiperVoice=PiperVoice)


def test_piper_modern_api(store, monkeypatch):
    calls = {'load': [], 'wav': [], 'stream': []}
    monkeypatch.setitem(sys.modules, 'piper', _modern_piper(calls))
    d = store / 'home' / 'models' / 'piper'
    _voice_files(d, 'tr_TR-dfki-medium', 'en_US-lessac-medium')
    eng = _engine(_adapter('piper'), 'PiperEngine', 'piper')
    eng.load()
    assert calls['load'] == []  # a voice is loaded when a take first asks for it

    s = dict(specs.find('piper').defaults, sentence_silence=0.0, speed=1.25)
    x, sr = eng.synth('Merhaba dünya.', s, 1)
    assert x.dtype == np.float32 and x.ndim == 1 and len(x) == 1200 and sr == 22050
    assert np.allclose(x, 0.5, atol=1e-3)
    cfg = calls['wav'][0]
    assert cfg.length_scale == pytest.approx(1 / 1.25) and cfg.noise_scale == 0.667 and cfg.noise_w_scale == 0.8
    eng.synth('Bir daha.', s, 2)
    assert calls['load'] == [(str(d / 'tr_TR-dfki-medium.onnx'), str(d / 'tr_TR-dfki-medium.onnx.json'))]  # loaded once

    # sentence silence: synthesize_wav() has none, so the streamed sentences are joined with that much silence
    x2, sr2 = eng.synth('One. Two. Three.', {**s, 'voice': 'en_US-lessac-medium', 'sentence_silence': 0.5}, 3)
    assert sr2 == 22050 and x2.dtype == np.float32 and x2.ndim == 1
    assert len(x2) == 3 * 1000 + 2 * 11025 and np.all(x2[1000:12025] == 0) and x2[0] == pytest.approx(0.25)
    assert len(calls['stream']) == 1 and len(calls['wav']) == 2 and len(calls['load']) == 2

    with pytest.raises(SystemExit, match='en_GB-alan-medium.*not in'):
        eng.synth('Hello.', {**s, 'voice': 'en_GB-alan-medium'}, 4)


def test_piper_modern_without_streaming_uses_synthesize_wav(store, monkeypatch):
    calls = {'load': [], 'wav': [], 'stream': []}
    monkeypatch.setitem(sys.modules, 'piper', _modern_piper(calls, rate=24000, stream=False))
    _voice_files(store / 'v', 'tr_TR-dfki-medium')
    eng = _engine(_adapter('piper'), 'PiperEngine', 'piper', {'model_dir': str(store / 'v')})
    eng.load()
    x, sr = eng.synth('Merhaba. Dünya.', specs.find('piper').defaults, 1)  # sentence_silence 0.2 by default
    assert len(x) == 1200 and sr == 24000 and len(calls['wav']) == 1 and calls['wav'][0].length_scale == 1.0


def test_piper_legacy_api(store, monkeypatch):
    calls = {'load': [], 'synth': []}
    monkeypatch.setitem(sys.modules, 'piper', _legacy_piper(calls))
    _voice_files(store / 'home' / 'models' / 'piper', 'tr_TR-dfki-medium')
    eng = _engine(_adapter('piper'), 'PiperEngine', 'piper')
    eng.load()
    assert eng.SynthesisConfig is None
    s = dict(specs.find('piper').defaults, speed=0.8, noise_scale=0.5, noise_w=0.6, sentence_silence=0.35)
    x, sr = eng.synth('Merhaba.', s, 1)
    assert x.dtype == np.float32 and x.ndim == 1 and len(x) == 800 and sr == 16000  # the rate from the voice's config
    assert np.allclose(x, -0.25, atol=1e-3)
    assert calls['synth'] == [{'length_scale': pytest.approx(1.25), 'noise_scale': 0.5, 'noise_w': 0.6, 'sentence_silence': 0.35}]
    eng.synth('Tekrar.', s, 2)
    assert len(calls['load']) == 1 and len(calls['synth']) == 2


def test_piper_tts_module_fallback(store, monkeypatch):
    calls = {'load': [], 'synth': []}
    monkeypatch.setitem(sys.modules, 'piper', None)  # `import piper` fails
    monkeypatch.setitem(sys.modules, 'piper_tts', _legacy_piper(calls, name='piper_tts'))
    mod = _adapter('piper')
    cls, config = mod._piper_voice_cls()
    assert cls is sys.modules['piper_tts'].PiperVoice and config is None

    _voice_files(store / 'v', 'tr_TR-dfki-medium')
    eng = _engine(mod, 'PiperEngine', 'piper', {'model_dir': str(store / 'v')})
    eng.load()
    x, sr = eng.synth('Merhaba.', specs.find('piper').defaults, 1)
    assert len(x) == 800 and sr == 16000 and len(calls['load']) == 1

    monkeypatch.setitem(sys.modules, 'piper_tts', None)  # neither: a message for the user, not a traceback
    with pytest.raises(SystemExit, match='piper-tts is not installed'):
        mod._piper_voice_cls()


def test_piper_voices_and_missing_files(store, monkeypatch):
    monkeypatch.delitem(sys.modules, 'piper', raising=False)
    mod = _adapter('piper')
    d = store / 'voices'
    eng = _engine(mod, 'PiperEngine', 'piper', {'model_dir': str(d)})
    assert eng.list_voices() == mod.DEFAULT_VOICES == ['tr_TR-dfki-medium', 'en_US-lessac-medium']  # no folder yet
    assert set(mod.DEFAULT_VOICES) <= set(mod.VOICE_META) and mod.VOICE_META['tr_TR-dfki-medium'].startswith('Turkish')
    with pytest.raises(SystemExit, match='Model Hub'):
        eng.load()

    _voice_files(d, 'en_GB-alan-medium')
    (d / 'notes.txt').write_text('')
    assert eng.list_voices() == ['en_GB-alan-medium'] == eng.voices()
    with pytest.raises(SystemExit, match=r'tr_TR-dfki-medium\.onnx.*tts-takes generate'):
        eng.load()  # the default voice is still missing
    _voice_files(d, 'tr_TR-dfki-medium')
    assert eng.list_voices() == ['en_GB-alan-medium', 'tr_TR-dfki-medium']
    assert 'piper' not in sys.modules  # reading the adapter and its voices never imported piper


# ---------------------------------------------------------------- qwen3-tts


class _Result:
    def __init__(self, audio, sample_rate=None):
        self.audio = audio
        if sample_rate:
            self.sample_rate = sample_rate


def _fake_mlx(monkeypatch, seen, models_by_dir):
    """mlx.core (seed and cache clearing recorded) and mlx_audio.tts.utils.load_model (a fake model per folder)."""
    core = _module(
        'mlx.core',
        random=types.SimpleNamespace(seed=lambda s: seen['seeds'].append(s)),
        clear_cache=lambda: seen['events'].append('clear'),
        float32='float32',
    )

    def load_model(path):
        seen['events'].append('load:' + os.path.basename(path))
        model = models_by_dir[os.path.basename(path)]()
        seen['refs'].append(weakref.ref(model))
        return model

    utils = _module('mlx_audio.tts.utils', load_model=load_model)
    tts = _module('mlx_audio.tts', utils=utils, __path__=[])
    for name, m in {
        'mlx': _module('mlx', core=core, __path__=[]),
        'mlx.core': core,
        'mlx_audio': _module('mlx_audio', tts=tts, __path__=[]),
        'mlx_audio.tts': tts,
        'mlx_audio.tts.utils': utils,
    }.items():
        monkeypatch.setitem(sys.modules, name, m)


def test_qwen3_custom_voice_design_fallback_and_switch(store, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr('platform.machine', lambda: 'arm64')
    specs._cache.clear()
    root = store / 'store'
    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', str(root))
    seen = {'seeds': [], 'events': [], 'refs': [], 'calls': []}

    class CustomVoice:
        sample_rate = 12000  # the results' own rate wins

        def generate_custom_voice(self, text, speaker, language='Auto', instruct=None, temperature=0.9):  # no `speed`
            seen['calls'].append(('custom', {'text': text, 'speaker': speaker, 'language': language, 'instruct': instruct}))
            yield _Result(np.full(1000, 0.1, np.float32), 24000)
            yield _Result([0.2] * 500, 24000)
            yield _Result(np.full((1, 300), 0.3, np.float32), 24000)

    class VoiceDesign:
        def generate_voice_design(self, text, language, instruct, speed=1.0):
            seen['calls'].append(('design', {'text': text, 'language': language, 'instruct': instruct, 'speed': speed}))
            return _Result(np.full(800, 0.5, np.float32), 22050)  # one result, not a generator

        def generate_custom_voice(self, **kw):
            raise AssertionError('a VoiceDesign model has no speakers')

    class GenerateOnly:
        sample_rate = 16000

        def generate(self, text, voice=None, speed=1.0, lang_code='a', **kwargs):
            seen['calls'].append(('generate', {'text': text, 'voice': voice, 'speed': speed, 'lang_code': lang_code, **kwargs}))
            return [types.SimpleNamespace(audio=np.ones(400, np.float32))]

    by_dir = {}
    for repo, cls in ((QWEN_REPO, CustomVoice), (QWEN_DESIGN, VoiceDesign), (QWEN_SMALL, GenerateOnly)):
        d = root / 'qwen3-tts' / repo.replace('/', '--')
        d.mkdir(parents=True)
        (d / 'config.json').write_text('{}')  # downloaded already (by the Studio's setup job): nothing is asked
        by_dir[d.name] = cls
    _fake_mlx(monkeypatch, seen, by_dir)
    mod = _adapter('qwen3-tts')
    monkeypatch.setattr(mod, 'ask', lambda q: pytest.fail(f'asked: {q}'))
    assert mod.VOICES[:4] == ['Vivian', 'Serena', 'Ryan', 'Aiden'] and set(mod.VOICES) == set(mod.VOICE_META)

    eng = _engine(mod, 'Qwen3TTSEngine', 'qwen3-tts')
    assert eng.list_voices() == mod.VOICES and eng.list_voices() is not mod.VOICES
    eng.load()
    assert seen['events'] == ['load:mlx-community--Qwen3-TTS-12Hz-1.7B-CustomVoice-4bit']  # the default model

    s = dict(specs.find('qwen3-tts').defaults, voice='Aiden', language='English', style_prompt='Warm, calm narrator', speed=1.2)
    x, sr = eng.synth('Hello there.', s, 42)
    assert x.dtype == np.float32 and x.ndim == 1 and len(x) == 1800 and sr == 24000
    assert np.allclose(x[:1000], 0.1) and np.allclose(x[1000:1500], 0.2) and np.allclose(x[1500:], 0.3)
    assert seen['seeds'] == [42]
    assert seen['calls'] == [
        ('custom', {'text': 'Hello there.', 'speaker': 'Aiden', 'language': 'English', 'instruct': 'Warm, calm narrator'})
    ]
    assert seen['events'][-1] == 'clear'  # MLX's cache is given back after every take

    # another model: the one loaded before is dropped (and its memory cleared) before the next is loaded
    seen['events'].clear()
    x, sr = eng.synth('Ahoy.', {**s, 'model': QWEN_DESIGN, 'style_prompt': 'A gravelly old sea captain'}, 7)
    assert len(x) == 800 and sr == 22050 and seen['seeds'] == [42, 7]
    assert seen['calls'][-1] == (
        'design',
        {'text': 'Ahoy.', 'language': 'English', 'instruct': 'A gravelly old sea captain', 'speed': 1.2},
    )
    assert seen['events'] == ['clear', 'load:mlx-community--Qwen3-TTS-12Hz-1.7B-VoiceDesign-4bit', 'clear']
    gc.collect()
    assert seen['refs'][0]() is None and eng.repo == QWEN_DESIGN

    # a model with only mlx-audio's generic generate()
    x, sr = eng.synth('Hi.', {**s, 'model': QWEN_SMALL}, 8)
    assert len(x) == 400 and sr == 16000  # no rate on the results: the model's
    assert seen['calls'][-1] == (
        'generate',
        {'text': 'Hi.', 'voice': 'Aiden', 'speed': 1.2, 'lang_code': 'English', 'instruct': 'Warm, calm narrator'},
    )
    gc.collect()
    assert seen['refs'][1]() is None and len(seen['refs']) == 3

    # the same model again: not loaded again
    eng.synth('Hi again.', {**s, 'model': QWEN_SMALL}, 9)
    assert len(seen['refs']) == 3

    # older MLX keeps clear_cache under mx.metal
    cleared = []
    eng.mx = types.SimpleNamespace(metal=types.SimpleNamespace(clear_cache=lambda: cleared.append(1)))
    eng._clear_cache()
    assert cleared == [1]


def test_qwen3_asks_before_downloading(store, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr('platform.machine', lambda: 'arm64')
    specs._cache.clear()
    root = store / 'store'
    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', str(root))
    mod = _adapter('qwen3-tts')
    asked, got = [], []

    def snapshot_download(repo_id, local_dir, revision):
        got.append((repo_id, local_dir, revision))
        with open(os.path.join(local_dir, 'config.json'), 'w') as f:
            f.write('{}')

    monkeypatch.setitem(sys.modules, 'huggingface_hub', _module('huggingface_hub', snapshot_download=snapshot_download))
    monkeypatch.setattr(mod, 'ask', lambda q: asked.append(q) or False)
    eng = _engine(mod, 'Qwen3TTSEngine', 'qwen3-tts')
    want = str(root / 'qwen3-tts' / 'mlx-community--Qwen3-TTS-12Hz-1.7B-CustomVoice-4bit')

    with pytest.raises(SystemExit, match='nothing downloaded'):
        eng._ensure_model(QWEN_REPO)
    assert len(asked) == 1 and want in asked[0] and 'about 1.3 GB' in asked[0] and 'Apache-2.0' in asked[0]
    assert got == []
    with pytest.raises(SystemExit, match='nothing downloaded'):
        eng._ensure_model(QWEN_REPO, interactive=False)
    assert len(asked) == 1  # not interactive: not even asked

    monkeypatch.setattr(mod, 'ask', lambda q: True)
    assert eng._ensure_model(QWEN_REPO) == want and got == [(QWEN_REPO, want, eng.spec['models']['revision'])]
    monkeypatch.setattr(mod, 'ask', lambda q: pytest.fail('asked although it is there'))
    assert eng._ensure_model(QWEN_REPO) == want and len(got) == 1

    # an earlier download in the Hugging Face cache is reused as it is (Model Hub counts it as downloaded too)
    snap = store / 'hf' / 'snapshots' / 'abc123'

    def cached(repo, f, revision):
        assert revision == eng.spec['models']['revisions'][repo]
        return str(snap / f) if repo == QWEN_DESIGN else None

    hub = _module('huggingface_hub', snapshot_download=snapshot_download, try_to_load_from_cache=cached)
    monkeypatch.setitem(sys.modules, 'huggingface_hub', hub)
    assert eng._ensure_model(QWEN_DESIGN) == str(snap) and len(got) == 1

    # a folder the user named holds one model, whichever is asked for
    monkeypatch.setenv('TTS_TAKES_QWEN3_TTS_DIR', str(store / 'mine'))
    assert eng.local_dir(QWEN_DESIGN) == eng.local_dir(QWEN_REPO) == str(store / 'mine')


def test_qwen3_pytorch_linux_backend(store, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr('platform.machine', lambda: 'x86_64')
    specs._cache.clear()
    root = store / 'store'
    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', str(root))

    seen = {'loads': [], 'seeds': [], 'cuda_seeds': [], 'events': [], 'calls': [], 'refs': [], 'in_infer': []}
    cuda_available = {'on': True}

    class FakeInferenceMode:
        def __enter__(self):
            seen['in_infer'].append(True)
            return self

        def __exit__(self, *a):
            return False

    class FakeTensor:
        def __init__(self, arr):
            self._arr = arr

        def detach(self):
            return self

        def cpu(self):
            return self

        def float(self):
            return self

        def numpy(self):
            return self._arr

    fake_torch = _module(
        'torch',
        bfloat16='bf16',
        float16='fp16',
        float32='fp32',
        manual_seed=lambda s: seen['seeds'].append(s),
        inference_mode=lambda: FakeInferenceMode(),
        cuda=types.SimpleNamespace(
            is_available=lambda: cuda_available['on'],
            is_bf16_supported=lambda: True,
            manual_seed_all=lambda s: seen['cuda_seeds'].append(s),
            empty_cache=lambda: seen['events'].append('cuda_clear'),
        ),
    )

    class CustomTorchModel:
        def get_supported_speakers(self):
            return ['Vivian', 'Serena', 'Ryan', 'Aiden', 'Ono_Anna', 'Uncle_Fu', 'Dylan', 'Eric', 'Sohee']

        def generate_custom_voice(self, text, speaker, language='Auto', instruct=None):
            seen['calls'].append(('custom', {'text': text, 'speaker': speaker, 'language': language, 'instruct': instruct}))
            return [FakeTensor(np.full(1200, 0.25, np.float32))], 24000

    class DesignTorchModel:
        def generate_voice_design(self, text, language, instruct):
            seen['calls'].append(('design', {'text': text, 'language': language, 'instruct': instruct}))
            return [np.full(900, -0.25, np.float32)], 24000

    by_dir = {}
    for repo, cls in ((QWEN_TORCH_SMALL, CustomTorchModel), (QWEN_TORCH_DESIGN, DesignTorchModel)):
        d = root / 'qwen3-tts' / repo.replace('/', '--')
        d.mkdir(parents=True)
        (d / 'config.json').write_text('{}')
        by_dir[d.name] = cls

    class FakeQwen3TTSModel:
        @staticmethod
        def from_pretrained(path, device_map=None, dtype=None, attn_implementation=None):
            seen['loads'].append((os.path.basename(path), device_map, dtype, attn_implementation))
            m = by_dir[os.path.basename(path)]()
            seen['refs'].append(weakref.ref(m))
            return m

    monkeypatch.setitem(sys.modules, 'torch', fake_torch)
    monkeypatch.setitem(sys.modules, 'qwen_tts', _module('qwen_tts', Qwen3TTSModel=FakeQwen3TTSModel))

    mod = _adapter('qwen3-tts')
    eng = _engine(mod, 'Qwen3TTSEngine', 'qwen3-tts')
    assert eng._backend() == 'torch'
    eng.load()
    assert seen['loads'] == [('Qwen--Qwen3-TTS-12Hz-0.6B-CustomVoice', 'cuda:0', 'bf16', 'sdpa')]

    s = dict(specs.find('qwen3-tts').defaults, voice='Ono Anna', language='Japanese', style_prompt='Gentle and warm')
    x, sr = eng.synth('Hello from Linux.', s, 77)
    assert x.dtype == np.float32 and x.ndim == 1 and len(x) == 1200 and sr == 24000
    assert seen['seeds'] == [77] and seen['cuda_seeds'] == [77] and seen['in_infer'] == [True]
    # 'Ono Anna' normalized to the model's supported 'Ono_Anna'
    assert seen['calls'][-1] == (
        'custom',
        {'text': 'Hello from Linux.', 'speaker': 'Ono_Anna', 'language': 'Japanese', 'instruct': 'Gentle and warm'},
    )
    assert seen['events'][-1] == 'cuda_clear'

    # Switching to VoiceDesign drops the old model, frees CUDA cache, and calls generate_voice_design
    seen['events'].clear()
    x, sr = eng.synth('Ahoy Linux.', {**s, 'model': QWEN_TORCH_DESIGN, 'style_prompt': 'Calm narrator'}, 9)
    assert len(x) == 900 and sr == 24000
    assert seen['calls'][-1] == ('design', {'text': 'Ahoy Linux.', 'language': 'Japanese', 'instruct': 'Calm narrator'})
    assert seen['events'] == ['cuda_clear', 'cuda_clear']
    gc.collect()
    assert seen['refs'][0]() is None

    # CPU fallback when CUDA is unavailable
    cuda_available['on'] = False
    eng_cpu = _engine(mod, 'Qwen3TTSEngine', 'qwen3-tts')
    eng_cpu.load()
    assert seen['loads'][-1] == ('Qwen--Qwen3-TTS-12Hz-0.6B-CustomVoice', 'cpu', 'fp32', 'sdpa')


# ---------------------------------------------------------------- kokoro and chatterbox in the central store


def test_kokoro_model_dir_central_then_legacy(store, monkeypatch):
    monkeypatch.setenv('XDG_CACHE_HOME', str(store / 'cache'))  # the legacy folder follows it, as in specs.py
    mod = _adapter('kokoro')
    eng = _engine(mod, 'KokoroEngine', 'kokoro')
    spec = specs.find('kokoro')
    assert eng.model_dir() == os.path.join(str(store), 'home', 'models', 'kokoro')  # without TTS_TAKES_MODELS_DIR

    root = store / 'store'
    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', str(root))
    central, legacy = root / 'kokoro', store / 'cache' / 'tts-takes' / 'kokoro'
    assert eng.model_dir() == str(central) == spec.model_dir()  # nothing anywhere: where downloads go

    for d in (central, legacy):
        d.mkdir(parents=True)
    for f in ('kokoro-v1.0.onnx', 'voices-v1.0.bin'):
        (legacy / f).write_bytes(b'x')
    (central / 'kokoro-v1.0.onnx').write_bytes(b'x')  # half a download in the central store
    assert eng.model_dir() == str(legacy) == spec.model_dir()  # an earlier download is reused
    (central / 'voices-v1.0.bin').write_bytes(b'x')
    assert eng.model_dir() == str(central) == spec.model_dir()

    monkeypatch.setenv('TTS_TAKES_KOKORO_DIR', str(store / 'mine'))
    assert eng.model_dir() == str(store / 'mine') == spec.model_dir()
    assert _engine(mod, 'KokoroEngine', 'kokoro', {'model_dir': '/cfg'}).model_dir() == '/cfg'


def _fake_chatterbox(monkeypatch, loaded, hub):
    torch = types.SimpleNamespace(
        cuda=types.SimpleNamespace(is_available=lambda: False, empty_cache=lambda: None),
        backends=types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False)),
    )
    model = types.SimpleNamespace(sr=24000, watermarker=None)
    tts = _module(
        'chatterbox.tts', ChatterboxTTS=types.SimpleNamespace(from_local=lambda path, dev: loaded.append(path) or model)
    )
    monkeypatch.setitem(sys.modules, 'torch', torch)
    monkeypatch.setitem(sys.modules, 'chatterbox', _module('chatterbox', tts=tts, __path__=[]))
    monkeypatch.setitem(sys.modules, 'chatterbox.tts', tts)
    monkeypatch.setitem(sys.modules, 'huggingface_hub', hub)


def _untouchable(*a, **k):
    raise AssertionError('the Hugging Face cache or network was used')


def test_chatterbox_central_store(store, monkeypatch):
    root = store / 'store'
    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', str(root))
    spec = specs.find('chatterbox')
    m = spec.models
    central = root / 'chatterbox' / 'ResembleAI--chatterbox'
    assert str(central) == spec.hf_local_dir()
    loaded, asked, got = [], [], []
    hub = _module(
        'huggingface_hub', hf_hub_download=_untouchable, snapshot_download=_untouchable, try_to_load_from_cache=_untouchable
    )
    _fake_chatterbox(monkeypatch, loaded, hub)
    mod = _adapter('chatterbox')
    monkeypatch.setattr(mod, 'ask', lambda q: asked.append(q) or False)

    def engine():
        e = _engine(mod, 'ChatterboxEngine', 'chatterbox', {'device': 'cpu'})
        e.spec['models']['sha256'] = {f: hashlib.sha256(b'x').hexdigest() for f in m['files']}
        e.load()
        return e

    # every weight file in the central store: loaded from there, Hugging Face untouched
    central.mkdir(parents=True)
    for f in m['files']:
        (central / f).write_bytes(b'x')
    engine()
    assert loaded == [str(central)] and asked == []

    (central / 'conds.pt').write_bytes(b'corrupted')
    with pytest.raises(SystemExit, match=r'conds.pt: SHA-256 mismatch'):
        engine()
    assert loaded == [str(central)]  # no loading or silent replacement of the damaged file

    # one missing there, an earlier download in the Hugging Face cache: that one is reused, nothing downloaded
    (central / m['files'][-1]).unlink()
    snap = store / 'hf' / 'snapshots' / m['revision']
    snap.mkdir(parents=True)
    for f in m['files']:
        (snap / f).write_bytes(b'x')
    hub.try_to_load_from_cache = lambda repo, f, revision=None: got.append((repo, f, revision)) or str(snap / f)
    engine()  # read from the cache on disk: nothing asks Hugging Face (an engine process has no internet)
    assert loaded[-1] == str(snap) and asked == [] and [g[1] for g in got] == m['files']
    assert {g[2] for g in got} == {m['revision']}

    # nowhere: asked (naming the central folder); answering no downloads nothing
    hub.try_to_load_from_cache = lambda repo, f, revision=None: None
    hub.hf_hub_download = _untouchable
    with pytest.raises(SystemExit, match='nothing downloaded'):
        engine()
    assert len(asked) == 1 and str(central) in asked[0]

    # a yes downloads the pinned revision into the central store, not the Hugging Face cache
    monkeypatch.setattr(mod, 'ask', lambda q: True)

    def download(repo, revision, local_dir, allow_patterns):
        got.append(('snapshot', repo, revision, local_dir, allow_patterns))
        (central / 'conds.pt').write_bytes(b'x')

    hub.snapshot_download = download
    engine()
    assert got[-1] == ('snapshot', 'ResembleAI/chatterbox', m['revision'], str(central), list(m['files']))
    assert loaded[-1] == str(central)


@pytest.mark.parametrize('platform,machine,count', [('linux', 'x86_64', 3), ('darwin', 'arm64', 4)])
def test_all_qwen_choices_are_pinned(store, monkeypatch, platform, machine, count):
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.setattr('platform.machine', lambda: machine)
    monkeypatch.setenv('TTS_TAKES_MODELS_DIR', str(store / 'empty'))
    spec = specs.find('qwen3-tts')
    model = spec.models
    assert model['revision'] == model['revisions'][model['hf_repo']]
    choices = spec.controls['model']['options']
    assert len(choices) == count and engine_ops.hf_allow_patterns(spec) is None
    downloads = []

    def snapshot_download(repo_id, revision, local_dir):
        assert len(bytes.fromhex(revision)) == 20
        assert revision == model['revisions'][repo_id]
        downloads.append(repo_id)

    mod = _adapter('qwen3-tts')
    engine = _engine(mod, 'Qwen3TTSEngine', 'qwen3-tts')
    monkeypatch.setattr(mod, 'ask', lambda q: True)
    monkeypatch.setitem(sys.modules, 'huggingface_hub', _module('huggingface_hub', snapshot_download=snapshot_download))
    for repo in choices:
        engine._ensure_model(repo)
    with pytest.raises(SystemExit, match='No pinned revision'):
        engine._ensure_model('unlisted/model')
    assert downloads == choices


def test_incomplete_model_preserves_previous_file_and_other_downloads(tmp_path, monkeypatch):
    import io

    destination = tmp_path / 'voice.onnx'
    destination.write_bytes(b'keep')
    other = tmp_path / 'voice.onnx.part'
    other.write_bytes(b'other')

    def open_download(url, timeout):
        assert timeout > 0
        response = io.BytesIO(b'partial')
        response.headers = {'Content-Length': '40'}
        return response

    monkeypatch.setattr(models.urllib.request, 'urlopen', open_download)
    with pytest.raises(SystemExit, match='incomplete download'):
        models.download_file('https://example.invalid/voice', str(destination))
    assert destination.read_bytes() == b'keep' and other.read_bytes() == b'other'
    assert set(tmp_path.iterdir()) == {destination, other}


def test_catalog_chatterbox_requires_matching_hashes(env, fake_hf_hub):
    """Hugging Face's own hashes match (it serves what it lists), the description's do not: refused."""
    spec = specs.find('chatterbox')
    assert set(spec.models['files']) == set(spec.models['sha256'])
    assert all(len(bytes.fromhex(value)) == 32 for value in spec.models['sha256'].values())
    fake_hf_hub.add(spec.models['hf_repo'], spec.models['revision'], {f: b'invalid' for f in spec.models['files']})
    with pytest.raises(SystemExit, match='SHA-256 mismatch'):
        engine_ops.fetch_weights(spec, lambda *a, **kw: None)


def test_doctor_checks_managed_files_before_reporting_ready(env, capsys):
    from tts_takes import doctor

    spec = specs.find('chatterbox')
    spec.models['sha256'] = {name: hashlib.sha256(b'good').hexdigest() for name in spec.models['files']}
    for name in spec.models['files']:
        _write(os.path.join(spec.hf_local_dir(), name), b'good')
    assert doctor._models(spec, {}, sys.executable, None) == 0
    assert 'SHA-256 verified' in capsys.readouterr().out
    _write(os.path.join(spec.hf_local_dir(), 'conds.pt'), b'changed')
    assert doctor._models(spec, {}, sys.executable, None) == 1
    assert 'conds.pt: SHA-256 mismatch' in capsys.readouterr().out
    assert doctor._models(spec, {'model_dir': str(env['tmp'] / 'elsewhere')}, sys.executable, None) == 1
    assert 'missing' in capsys.readouterr().out


def test_doctor_compares_an_engine_environment_with_its_lock(env, monkeypatch, capsys):
    from tts_takes import doctor

    spec = specs.read(specs.catalog_folder('kokoro'))
    seen = []

    def fake_run(out, rc=0):
        def run(cmd, **kw):
            seen.append(cmd)
            return types.SimpleNamespace(returncode=rc, stdout='', stderr=out)

        monkeypatch.setattr(doctor.subprocess, 'run', run)

    monkeypatch.setattr(manage, '_uv', lambda: 'uv')
    fake_run('Would uninstall 1 package\n - tts-takes-engine==0.1.0 (from file:///x/engine)\n')
    doctor._packages(spec, 'py', 'kokoro')
    assert 'packages exactly as its lock names them' in capsys.readouterr().out
    assert seen[-1][1:3] == ['pip', 'sync'] and {'--dry-run', '--offline', '--require-hashes'} <= set(seen[-1])

    fake_run(' - attrs==25.4.0\n + attrs==26.1.0\n - six==1.17.0\n')
    doctor._packages(spec, 'py', 'kokoro')
    out = capsys.readouterr().out
    assert 'differ from its lock: - attrs==25.4.0, + attrs==26.1.0, - six==1.17.0' in out
    assert 'tts-takes engine update kokoro' in out

    fake_run('error: network connectivity is disabled', rc=2)
    doctor._packages(spec, 'py', 'kokoro')
    assert 'cannot compare' in capsys.readouterr().out

    del spec.runtime['lock']  # an environment made before the catalog locked its packages
    doctor._packages(spec, 'py', 'kokoro')
    out = capsys.readouterr().out
    assert 'added before its packages were locked' in out and 'engine update kokoro' in out


def test_hugging_face_downloads_take_only_what_the_commit_lists(tmp_path, monkeypatch, fake_hf_hub):
    """tts-takes' own Hugging Face download: a pinned commit only, every file against the hash listed for it (git's
    for small files too), no file outside its folder, and the token (if any) only to Hugging Face itself."""
    rev = 'b' * 40
    fake_hf_hub.add('org/m', rev, {'config.json': b'{}', 'big.bin': b'z' * 5000})
    dest = tmp_path / 'm'
    with pytest.raises(SystemExit, match='only a pinned commit'):
        models.hf_download('org/m', 'main', str(dest))
    assert models.hf_download('org/m', rev, str(dest)) == 2
    assert (dest / 'big.bin').read_bytes() == b'z' * 5000 and not (dest / models.STAGE).exists()
    assert models.hf_download('org/m', rev, str(dest)) == 0  # already there and whole: nothing again

    fake_hf_hub.tamper['config.json'] = b'{"x"}'  # a small file: checked against its git object hash
    with pytest.raises(SystemExit, match='checksum does not match'):
        models.hf_download('org/m', rev, str(tmp_path / 'other'))
    assert not (tmp_path / 'other' / 'config.json').exists()

    fake_hf_hub.add('org/evil', rev, {'../outside.txt': b'x'})
    with pytest.raises(SystemExit, match='refusing a file named'):
        models.hf_download('org/evil', rev, str(tmp_path / 'evil'))
    assert not (tmp_path / 'outside.txt').exists()

    fake_hf_hub.auth.clear()
    fake_hf_hub.served.clear()
    monkeypatch.setenv('HF_TOKEN', 'hf_secret')
    fake_hf_hub.tamper.clear()
    models.hf_download('org/m', rev, str(tmp_path / 'with-token'))
    sent = list(zip(fake_hf_hub.served, fake_hf_hub.auth, strict=True))
    assert [p for p, a in sent if a == 'Bearer hf_secret'] == [
        f'/api/models/org/m/revision/{rev}', f'/org/m/resolve/{rev}/config.json', f'/org/m/resolve/{rev}/big.bin'
    ]  # fmt: skip
    assert [a for p, a in sent if p == '/cdn'] == [None]  # not on to where large files come from

    fake_hf_hub.answer_sha = 'c' * 40  # an answer about another commit than the one pinned
    with pytest.raises(SystemExit, match='not ' + rev):
        models.hf_download('org/m', rev, str(tmp_path / 'third'))


def test_an_engine_can_ask_only_for_models_its_description_pins(env, fake_hf_hub):
    spec = specs.find('qwen3-tts')
    repos = spec.models['revisions']
    assert all(models.hf_revision(spec, r) == rev for r, rev in repos.items())
    assert models.hf_revision(spec, 'someone/else') is None
    with pytest.raises(SystemExit, match='does not pin'):
        models.fetch_for_engine(spec, 'someone/else', lambda q: pytest.fail('asked'), print)
    repo = next(iter(repos))
    with pytest.raises(SystemExit, match='nothing downloaded'):
        models.fetch_for_engine(spec, repo, lambda q: False, print)
    assert fake_hf_hub.served == []
    fake_hf_hub.add(repo, repos[repo], {'config.json': b'{}'})
    assert models.fetch_for_engine(spec, repo, lambda q: True, print) == spec.hf_local_dir(repo)
