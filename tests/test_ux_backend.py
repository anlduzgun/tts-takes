"""UX overhaul backend: promoted_line, notebook/cell undo, target progress logs, audition cache, Quick Lab scratch run."""

import json
import os
import sys
import time

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

SRC = os.path.join(os.path.dirname(__file__), '..', 'src')
sys.path.insert(0, SRC)
from tts_takes import config_edit, notebooks, projects, specs  # noqa: E402
from tts_takes.api import engine_ops  # noqa: E402
from tts_takes.api.app import create_app  # noqa: E402
from tts_takes.project import Project  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('TTS_TAKES_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TTS_TAKES_SECRET_BACKEND', 'file')
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    monkeypatch.delenv('GOOGLE_API_KEY', raising=False)
    specs._cache.clear()
    return tmp_path


@pytest.fixture
def fake_synth(monkeypatch):
    calls = []

    def fake(project, engine, text, settings=None, seed=None, out_path=None, **kw):
        calls.append({'engine': engine, 'text': text, 'out_path': out_path})
        if text == 'boom':
            raise SystemExit('engine exploded')
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        sr = 24000
        t = np.linspace(0, 0.2, int(sr * 0.2), endpoint=False)
        sf.write(out_path, 0.25 * np.sin(2 * np.pi * 220 * t), sr, subtype='PCM_16')
        return {
            'engine': engine,
            'provider_type': specs.find(engine).provider_type,
            'settings': settings or {},
            'seed': seed or 7,
            'text': text,
            'source_text': text,
            'phonemes': None,
            'emphasis': {},
            'by': kw.get('by', 'notebook'),
            'created': '2026-12-13T10:00:00',
            'dur': 0.2,
            'lufs': -18.0,
            'peak_db': -12.0,
            'pauses': [],
            'pitch_hz': 220.0,
            'pitch_range_st': 0.0,
            'outline': [0.5] * 8,
        }

    monkeypatch.setattr(notebooks, 'synth_single', fake)
    monkeypatch.setattr(engine_ops, 'synth_single', fake)
    return calls


def _lab(env, name='lab'):
    cfg = config_edit.create_project_wizard(str(env / name), title='Lab', template='lab')
    p = Project(cfg)
    nid = notebooks.list_notebooks(p)[0]['id']
    return p, nid


def _target(tid='t1'):
    return {'id': tid, 'label': 'Kokoro', 'engine': 'kokoro', 'settings': {'voice': 'af_heart'}, 'seed': 7}


def _wait_job(tc, job_id, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = next((j for j in tc.get('/api/jobs').json()['jobs'] if j['id'] == job_id), None)
        if job and job['status'] in ('done', 'failed'):
            return job
        time.sleep(0.05)
    raise AssertionError(f'job {job_id} did not finish')


def test_promote_persists_promoted_line(env, fake_synth):
    p, nid = _lab(env)
    cid = notebooks.get_notebook(p, nid)['cells'][0]['id']
    notebooks.update_cell(p, nid, cid, {'text': 'Hello there.', 'targets': [_target()]})
    out = notebooks.run_cell(p, nid, cid, log=lambda *a, **k: None)[0]
    res = notebooks.promote_to_script(p, nid, cid, output_id=out['id'])
    assert set(res) == {'line', 'take'} and res['take']
    outs = notebooks.get_notebook(p, nid)['cells'][0]['outputs']
    assert outs[0]['promoted_line'] == res['line']
    # Promoting text only (no output) leaves outputs untouched
    res2 = notebooks.promote_to_script(Project(p.config_path), nid, cid)
    assert res2['take'] is None
    assert notebooks.get_notebook(p, nid)['cells'][0]['outputs'][0]['promoted_line'] == res['line']


def test_run_cell_logs_target_progress(env, fake_synth):
    p, nid = _lab(env)
    cid = notebooks.get_notebook(p, nid)['cells'][0]['id']
    notebooks.update_cell(p, nid, cid, {'text': 'Hi.', 'targets': [_target('t1'), _target('t2')]})
    lines = []
    notebooks.run_cell(p, nid, cid, log=lambda m, **k: lines.append(m))
    marks = [m for m in lines if m.startswith('target:')]
    assert marks == ['target:t1:start', 'target:t1:done', 'target:t2:start', 'target:t2:done']

    notebooks.update_cell(p, nid, cid, {'text': 'boom'})
    lines.clear()
    with pytest.raises(SystemExit):
        notebooks.run_cell(p, nid, cid, log=lambda m, **k: lines.append(m))
    assert lines == ['target:t1:start', 'target:t1:failed']
    assert len(notebooks.get_notebook(p, nid)['cells'][0]['outputs']) == 2


def test_partial_run_keeps_first_take_and_concurrent_edits(env, fake_synth, monkeypatch):
    p, nid = _lab(env)
    cid = notebooks.get_notebook(p, nid)['cells'][0]['id']
    notebooks.update_cell(p, nid, cid, {'text': 'First version', 'targets': [_target('t1'), _target('t2')]})
    synth = notebooks.synth_single

    def run(*args, **kw):
        if fake_synth:
            raise SystemExit('second engine failed')
        notebooks.update_cell(p, nid, cid, {'text': 'Next version'})
        return synth(*args, **kw)

    monkeypatch.setattr(notebooks, 'synth_single', run)
    with pytest.raises(SystemExit, match='second engine failed'):
        notebooks.run_cell(p, nid, cid, by='codex')
    cell = notebooks.get_notebook(p, nid)['cells'][0]
    assert cell['text'] == 'Next version'
    (output,) = cell['outputs']
    assert output['by'] == 'codex' and output['target_id'] == 't1' and output['source_text'] == 'First version'
    assert os.path.isfile(p.file(output['file']))


def test_notebook_soft_delete_and_restore(env):
    p, nid = _lab(env)
    notebooks.delete_notebook(p, nid)
    assert os.path.isfile(os.path.join(p.notebooks_dir, '.trash', f'{nid}.lab.json'))
    assert notebooks.list_notebooks(p) == []
    with pytest.raises(SystemExit):
        notebooks.get_notebook(p, nid)

    nb = notebooks.restore_notebook(p, nid)
    assert nb['id'] == nid and [n['id'] for n in notebooks.list_notebooks(p)] == [nid]
    assert not os.path.exists(os.path.join(p.notebooks_dir, '.trash', f'{nid}.lab.json'))
    with pytest.raises(SystemExit, match='not found'):
        notebooks.restore_notebook(p, nid)

    # Conflict: a live notebook with the same id exists
    notebooks.delete_notebook(p, nid)
    notebooks.create_notebook(p, title='Again', cells=[], notebook_id=nid)
    with pytest.raises(SystemExit, match='already exists'):
        notebooks.restore_notebook(p, nid)
    # Deleting again overwrites the trashed copy
    notebooks.delete_notebook(p, nid)
    assert notebooks.restore_notebook(p, nid)['title'] == 'Again'


def test_restore_cell(env):
    p, nid = _lab(env)
    first = notebooks.get_notebook(p, nid)['cells'][0]
    md = notebooks.add_cell(p, nid, kind='markdown', data={'markdown': 'note'})
    notebooks.delete_cell(p, nid, first['id'])
    assert notebooks.restore_cell(p, nid, first, 0) == first
    assert [c['id'] for c in notebooks.get_notebook(p, nid)['cells']] == [first['id'], md['id']]
    with pytest.raises(SystemExit, match='already exists'):
        notebooks.restore_cell(p, nid, first, 0)
    with pytest.raises(SystemExit):
        notebooks.restore_cell(p, nid, {'id': 'c_x', 'kind': 'bogus'}, 0)
    # Index is clamped
    notebooks.restore_cell(p, nid, {'id': 'c_end', 'kind': 'markdown', 'markdown': ''}, 99)
    assert notebooks.get_notebook(p, nid)['cells'][-1]['id'] == 'c_end'


def test_restore_routes(env):
    tc = TestClient(create_app())
    p, nid = _lab(env)
    pid = projects.pid(p.config_path)
    cell = notebooks.get_notebook(p, nid)['cells'][0]

    r = tc.delete(f'/api/projects/{pid}/notebooks/{nid}/cells/{cell["id"]}')
    assert r.status_code == 200
    r = tc.post(f'/api/projects/{pid}/notebooks/{nid}/cells/restore', json={'cell': cell, 'index': 0})
    assert r.status_code == 200 and r.json()['cell']['id'] == cell['id']
    r = tc.post(f'/api/projects/{pid}/notebooks/{nid}/cells/restore', json={'cell': cell, 'index': 0})
    assert r.status_code == 409

    assert tc.delete(f'/api/projects/{pid}/notebooks/{nid}').status_code == 200
    assert tc.get(f'/api/projects/{pid}/notebooks').json()['notebooks'] == []
    r = tc.post(f'/api/projects/{pid}/notebooks/{nid}/restore')
    assert r.status_code == 200 and r.json()['notebook']['id'] == nid
    assert tc.post(f'/api/projects/{pid}/notebooks/{nid}/restore').status_code == 404


def test_preview_with_isolated_engine_without_project(env, monkeypatch):
    from unittest.mock import Mock

    from tts_takes import generate, models

    engine = Mock(python=str(env / 'isolated' / 'bin' / 'python'))
    engine.call.side_effect = [{'fresh': False}, {'duration': 1, 'seconds': 0.1, 'note': None}]
    monkeypatch.setattr(generate, 'engine_process', lambda project, name: engine)
    monkeypatch.setattr(models, 'ensure', Mock())
    logs = []
    generate.run_engine(None, 'kokoro', [{'label': 'preview'}], logs.append)
    assert engine.python in logs[0]
    assert [call.args[0] for call in engine.call.call_args_list] == ['load', 'synth']
    engine.connect.return_value.close.assert_called_once()


def test_audition_cache(env, fake_synth):
    k1 = engine_ops.audition_cache_key('kokoro', 'Hi', {'voice': 'af_heart', 'speed': 1.0}, 7)
    k2 = engine_ops.audition_cache_key('kokoro', 'Hi', {'speed': 1.0, 'voice': 'af_heart'}, 7)
    assert k1 == k2 and len(k1) == 64
    assert engine_ops.audition_cache_key('kokoro', 'Hi', {'voice': 'af_bella', 'speed': 1.0}, 7) != k1
    assert engine_ops.audition_cache_key('kokoro', 'Hi', {'voice': 'af_heart', 'speed': 1.0}, 8) != k1

    logs = []
    r1 = engine_ops.audition_task('kokoro', 'Hi', {'voice': 'af_heart', 'speed': 1.0}, 7, lambda m, **k: logs.append(m))
    assert len(fake_synth) == 1
    assert r1['file'] == f'{k1}.wav' and r1['url'] == f'/api/auditions/{k1}.wav'
    assert os.path.isfile(os.path.join(engine_ops.auditions_dir(), r1['file']))

    r2 = engine_ops.audition_task('kokoro', 'Hi', {'speed': 1.0, 'voice': 'af_heart'}, 7, lambda m, **k: logs.append(m))
    assert len(fake_synth) == 1  # cache hit: engine not called
    assert r2 == json.loads(json.dumps(r1))
    assert any('cached' in m for m in logs)

    # Served by the same audition route
    tc = TestClient(create_app())
    assert tc.get(r2['url']).status_code == 200


def _ready_kokoro(project=None):
    return [
        {
            'name': 'kokoro',
            'title': 'Kokoro',
            'provider_type': 'local',
            'availability': 'installed',
            'runnable': True,
            'models_ready': True,
            'defaults': {'voice': 'af_heart'},
        },
        {
            'name': 'chatterbox',
            'title': 'Chatterbox',
            'provider_type': 'local',
            'availability': 'installable',
            'runnable': True,
            'models_ready': False,
            'defaults': {},
        },
    ]


def test_scratch_run(env, fake_synth, monkeypatch):
    monkeypatch.setattr(engine_ops, 'list_hub_engines', _ready_kokoro)
    tc = TestClient(create_app())
    r = tc.post('/api/scratch/run', json={'text': 'Quick test line.', 'engines': None})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {'project_id', 'notebook_id', 'cell_id', 'job'}
    job = _wait_job(tc, body['job']['id'])
    assert job['status'] == 'done', job

    p = Project(projects.find(body['project_id']))
    assert p.root == os.path.join(specs.home(), 'scratch')
    nb = notebooks.get_notebook(p, body['notebook_id'])
    assert nb['title'] == 'Quick Lab'
    assert [c['id'] for c in nb['cells']] == [body['cell_id']]
    cell = nb['cells'][0]
    assert cell['text'] == 'Quick test line.'
    assert [t['engine'] for t in cell['targets']] == ['kokoro']
    assert len(cell['outputs']) == 1
    assert any(s['id'] == body['project_id'] for s in tc.get('/api/projects').json()['projects'])

    # Second run reuses the project and notebook, appending a new cell
    r2 = tc.post('/api/scratch/run', json={'text': 'Another.', 'engines': ['kokoro']}).json()
    assert r2['project_id'] == body['project_id'] and r2['notebook_id'] == body['notebook_id']
    _wait_job(tc, r2['job']['id'])
    assert len(notebooks.get_notebook(p, body['notebook_id'])['cells']) == 2

    assert tc.post('/api/scratch/run', json={'text': '  '}).status_code == 400
    assert tc.post('/api/scratch/run', json={'text': 'x', 'engines': ['chatterbox']}).status_code == 400


def test_scratch_run_no_ready_engines(env, monkeypatch):
    monkeypatch.setattr(engine_ops, 'list_hub_engines', lambda project=None: _ready_kokoro()[1:])
    tc = TestClient(create_app())
    r = tc.post('/api/scratch/run', json={'text': 'Hello', 'engines': None})
    assert r.status_code == 400 and 'No ready engines' in r.json()['detail']


# --- memory and CPU: nothing is started or re-read just to show a page or replay a clip ------------------------------


def _no_processes(monkeypatch):
    """Any subprocess or engine process started from here on fails the test."""

    def boom(*a, **k):
        raise AssertionError(f'started a process: {a[:1]}')

    monkeypatch.setattr(engine_ops.subprocess, 'run', boom)
    monkeypatch.setattr(engine_ops.subprocess, 'Popen', boom)
    monkeypatch.setattr(engine_ops, 'list_voices', boom)


def test_kokoro_voices_read_from_zip_without_engine_process(env, monkeypatch):
    import zipfile

    d = env / 'kokoro'
    d.mkdir()
    monkeypatch.setenv('TTS_TAKES_KOKORO_DIR', str(d))
    spec = specs.find('kokoro')
    _no_processes(monkeypatch)
    engine_ops._kokoro_voices_cache.clear()
    assert engine_ops._engine_voices(None, spec) == []  # not downloaded yet: empty, and still nothing started

    path = d / 'voices-v1.0.bin'
    with zipfile.ZipFile(path, 'w') as zf:
        for v in ('bm_george', 'af_heart', 'am_onyx'):
            zf.writestr(v + '.npy', b'not a real array: the names are all that is read')
    assert engine_ops._engine_voices(None, spec) == ['af_heart', 'am_onyx', 'bm_george']

    # cached by (path, mtime): a second call does not open the file again, a changed file is read again
    opened = []
    real = zipfile.ZipFile
    monkeypatch.setattr(engine_ops.zipfile, 'ZipFile', lambda *a, **k: opened.append(a) or real(*a, **k))
    assert engine_ops.kokoro_voices_on_disk(spec) == ['af_heart', 'am_onyx', 'bm_george'] and opened == []
    with real(path, 'w') as zf:
        zf.writestr('zf_xiaobei.npy', b'')
    os.utime(path, ns=(1, 1))
    assert engine_ops.kokoro_voices_on_disk(spec) == ['zf_xiaobei'] and len(opened) == 1


def test_hf_cache_check_reads_disk_without_subprocess(env, monkeypatch):
    monkeypatch.delenv('HF_HUB_CACHE', raising=False)
    monkeypatch.delenv('HUGGINGFACE_HUB_CACHE', raising=False)
    monkeypatch.setenv('HF_HOME', str(env / 'hf'))
    _no_processes(monkeypatch)
    spec = specs.find('chatterbox')
    m = spec.models
    repo, rev, files = m['hf_repo'], m['revision'], list(m['files'])
    assert engine_ops.hf_hub_dir() == str(env / 'hf' / 'hub')
    assert engine_ops._models_state(spec)[:2] == (False, [{'file': repo, 'size': m.get('size', '?')}])

    snap = env / 'hf' / 'hub' / ('models--' + repo.replace('/', '--')) / 'snapshots'
    other = snap / 'some-other-revision'
    other.mkdir(parents=True)
    for f in files:
        (other / f).write_bytes(b'x')
    assert not engine_ops.hf_files_cached(repo, files, rev)  # the pinned revision is what counts
    assert engine_ops.hf_files_cached(repo, files)  # no revision asked for: any complete snapshot

    (snap / rev).mkdir()
    for f in files[:-1]:
        (snap / rev / f).write_bytes(b'x')
    assert not engine_ops._models_state(spec)[0]  # one file still missing
    (snap / rev / files[-1]).write_bytes(b'x')
    ready, missing, where = engine_ops._models_state(spec)
    assert ready and missing == [] and where.endswith(os.path.join('hf', 'hub'))

    # a branch or tag name is followed through refs/<name> to its snapshot
    refs = snap.parent / 'refs'
    refs.mkdir()
    (refs / 'main').write_text(rev)
    assert engine_ops.hf_files_cached(repo, files, 'main') and not engine_ops.hf_files_cached(repo, files, 'dev')

    # and without HF_HOME, the cache is under XDG_CACHE_HOME
    monkeypatch.delenv('HF_HOME')
    monkeypatch.setenv('XDG_CACHE_HOME', str(env / 'xdg'))
    assert engine_ops.hf_hub_dir() == str(env / 'xdg' / 'huggingface' / 'hub')


def test_hub_engines_cached_but_running_state_live(env, monkeypatch):
    from tts_takes import engine_client

    engine_ops.invalidate_hub_cache()
    built = []
    real = engine_ops._hub_engines_static
    monkeypatch.setattr(engine_ops, '_hub_engines_static', lambda project=None: built.append(1) or real(project))
    procs = []
    monkeypatch.setattr(engine_client, 'running', lambda rss=True: list(procs))

    first = {e['name']: e for e in engine_ops.list_hub_engines()}
    assert first['kokoro']['running'] is False and first['kokoro']['running_rss_mb'] is None
    procs += [
        {'engine': 'kokoro', 'pid': 11, 'rss_mb': 300.5},
        {'engine': 'kokoro', 'pid': 12, 'rss_mb': 100.0},
        {'engine': 'chatterbox', 'pid': 13, 'rss_mb': None},
    ]
    again = {e['name']: e for e in engine_ops.list_hub_engines()}
    assert built == [1]  # the slow part was reused ...
    assert again['kokoro']['running'] and again['kokoro']['running_pids'] == [11, 12]  # ... what runs is read anew
    assert again['kokoro']['running_rss_mb'] == 400.5
    assert again['chatterbox']['running'] and again['chatterbox']['running_rss_mb'] is None

    engine_ops.invalidate_hub_cache()
    engine_ops.list_hub_engines()
    assert built == [1, 1]
    # the routes that change the hub drop the cache
    tc = TestClient(create_app())
    monkeypatch.setattr(engine_client, 'stop', lambda name=None: 0)
    assert tc.post('/api/hub/engines/all/stop').status_code == 200
    engine_ops.list_hub_engines()
    assert built == [1, 1, 1]


@pytest.mark.skipif(os.name == 'nt', reason='Shared Unix engine daemon')
def test_running_reports_rss(tmp_path, monkeypatch):
    from tts_takes import engine_client

    monkeypatch.setenv('TTS_TAKES_RUN', str(tmp_path))
    me = os.getpid()
    (tmp_path / 'fake-abc.json').write_text(json.dumps({'engine': 'fake', 'pid': me, 'started': 0}))
    (tmp_path / 'fake-abc.sock').write_text('')
    with monkeypatch.context() as m:
        m.setattr(engine_client, '_rss_mb', lambda pids: {me: 12.5} if pids == [me] else {})
        assert [(p['pid'], p['rss_mb']) for p in engine_client.running()] == [(me, 12.5)]
        assert engine_client.running(rss=False)[0]['rss_mb'] is None

    # the real `ps`: a number where it works, nothing (never an error) where it is missing or not allowed
    mem = engine_client._rss_mb([me])
    assert mem == {} or mem[me] > 0

    def no_ps(*a, **k):
        raise OSError('no ps here')

    monkeypatch.setattr(engine_client.subprocess, 'run', no_ps)
    assert engine_client._rss_mb([me]) == {}
    assert engine_client.running()[0]['rss_mb'] is None

    monkeypatch.delenv('TTS_TAKES_ENGINE_IDLE', raising=False)
    assert engine_client.idle_seconds() == 180  # heavy models leave memory three minutes after their last take
    monkeypatch.setenv('TTS_TAKES_ENGINE_IDLE', '45')
    assert engine_client.idle_seconds() == 45


def test_audio_stream_etag_304_and_ranges(env, monkeypatch):
    from tts_takes.api import routes_fs

    p, _ = _lab(env)
    wav = os.path.join(p.out, 'audio', 'clip.wav')
    os.makedirs(os.path.dirname(wav), exist_ok=True)
    sf.write(wav, np.zeros(2400, dtype=np.float32), 24000, subtype='PCM_16')
    size = os.path.getsize(wav)
    pid = projects.pid(p.config_path)
    url = f'/api/projects/{pid}/audio/audio/clip.wav'

    def no_project(*a, **k):
        raise AssertionError('streaming audio must not load the whole project')

    monkeypatch.setattr(routes_fs, 'Project', no_project)
    tc = TestClient(create_app())

    r = tc.get(url)
    assert r.status_code == 200 and len(r.content) == size
    etag = r.headers['etag']
    assert etag.startswith('"') and r.headers['cache-control'] == 'private, max-age=3600'

    r304 = tc.get(url, headers={'If-None-Match': etag})
    assert r304.status_code == 304 and r304.content == b'' and r304.headers['etag'] == etag
    assert tc.get(url, headers={'If-None-Match': f'"other", W/{etag}'}).status_code == 304
    assert tc.get(url, headers={'If-None-Match': '"other"'}).status_code == 200

    rng = tc.get(url, headers={'Range': 'bytes=0-127'})
    assert rng.status_code == 206 and len(rng.content) == 128
    assert rng.headers['content-range'] == f'bytes 0-127/{size}' and rng.headers['etag'] == etag
    tail = tc.get(url, headers={'Range': 'bytes=-10'})
    assert tail.status_code == 206 and tail.headers['content-range'] == f'bytes {size - 10}-{size - 1}/{size}'
    assert tc.get(url, headers={'Range': f'bytes={size}-'}).status_code == 416

    # the file changed: a new ETag, so the old one no longer gives a 304
    sf.write(wav, np.zeros(4800, dtype=np.float32), 24000, subtype='PCM_16')
    r2 = tc.get(url, headers={'If-None-Match': etag})
    assert r2.status_code == 200 and r2.headers['etag'] != etag

    # still confined to the project's folders, and an unknown project is still a 404
    assert tc.get(f'/api/projects/{pid}/audio/%2e%2e/%2e%2e/secret.wav').status_code in (403, 404)
    # refs/ means the refs folder: not the project's config, nor an .env beside it
    with open(os.path.join(p.root, '.env'), 'w') as f:
        f.write('SECRET=1\n')
    os.makedirs(os.path.join(p.root, 'refs'), exist_ok=True)
    sf.write(os.path.join(p.root, 'refs', 'voice.wav'), np.zeros(240, dtype=np.float32), 24000, subtype='PCM_16')
    assert tc.get(f'/api/projects/{pid}/audio/refs/voice.wav').status_code == 200
    for rel in ('refs/%2e%2e/.env', 'refs/%2e%2e/tts-takes.toml'):
        assert tc.get(f'/api/projects/{pid}/audio/{rel}').status_code == 403
    assert tc.get('/api/projects/nope/audio/audio/clip.wav').status_code == 404


def test_chatterbox_inference_mode_and_lazy_watermarker(monkeypatch, tmp_path):
    import importlib.util
    import types

    monkeypatch.syspath_prepend(os.path.join(os.path.dirname(__file__), '..', 'engine', 'src'))
    seen = {'inference': 0, 'in_inference': False, 'mps_empty': 0, 'cuda_empty': 0, 'perth': 0, 'marked': 0}

    def count(what):
        seen[what] += 1

    class InferenceMode:
        def __enter__(self):
            seen['inference'] += 1
            seen['in_inference'] = True

        def __exit__(self, *exc):
            seen['in_inference'] = False

    class Tensor:
        def __getattr__(self, name):  # squeeze / detach / cpu
            return lambda: self

        def numpy(self):
            return np.linspace(-0.5, 0.5, 2400)

    def generate(text, **kw):
        assert seen['in_inference'], 'generate() ran outside torch.inference_mode()'
        return Tensor()

    class Watermarker:
        def apply_watermark(self, y, sample_rate):
            seen['marked'] += 1
            return y

    def new_watermarker():
        seen['perth'] += 1
        return Watermarker()

    torch = types.SimpleNamespace(
        inference_mode=InferenceMode,
        manual_seed=lambda seed: None,
        cuda=types.SimpleNamespace(is_available=lambda: False, empty_cache=lambda: count('cuda_empty')),
        backends=types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: True)),
        mps=types.SimpleNamespace(empty_cache=lambda: count('mps_empty')),
    )
    own = Watermarker()
    models = [
        types.SimpleNamespace(sr=24000, generate=generate, conds='builtin', watermarker=own),
        types.SimpleNamespace(sr=24000, generate=generate, conds='builtin'),  # a Chatterbox without a watermarker of its own
    ]
    tts = types.SimpleNamespace(ChatterboxTTS=types.SimpleNamespace(from_local=lambda path, dev: models.pop(0)))
    monkeypatch.setitem(sys.modules, 'torch', torch)
    monkeypatch.setitem(sys.modules, 'chatterbox', types.SimpleNamespace(tts=tts))
    monkeypatch.setitem(sys.modules, 'chatterbox.tts', tts)
    monkeypatch.setitem(sys.modules, 'perth', types.SimpleNamespace(PerthImplicitWatermarker=new_watermarker))

    folder = specs.catalog_folder('chatterbox')  # the adapter in this source tree, not a copy installed earlier
    spec = specs.read(folder)
    mod_spec = importlib.util.spec_from_file_location('chatterbox_adapter_under_test', os.path.join(folder, 'adapter.py'))
    mod = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(mod)
    settings = {'exaggeration': 0.5, 'cfg': 0.5, 'temperature': 0.8}

    def engine():
        e = mod.ChatterboxEngine({'model_dir': str(tmp_path), 'device': 'cpu'})
        e.spec = spec.data
        e.load()
        return e

    eng = engine()
    assert eng.watermarker is own and seen['perth'] == 0  # Chatterbox's own watermarker, no second one loaded

    y, sr = eng.synth('Hello.', settings, 7)
    assert sr == 24000 and y.dtype == np.float32 and len(y) == 2400
    assert seen['inference'] == 1 and seen['mps_empty'] == 1 and seen['cuda_empty'] == 0 and seen['perth'] == 0

    y2, _ = eng.synth('Hello.', {**settings, 'deepen': 0.9}, 7)
    assert len(y2) > len(y) and seen['marked'] == 1 and seen['perth'] == 0 and seen['mps_empty'] == 2

    # The real model keeps the previous audio prompt until the adapter restores its original conditioning.
    def generate_with_reference(text, **kw):
        if kw['audio_prompt_path']:
            eng.model.conds = kw['audio_prompt_path']
        return generate(text, **kw)

    eng.model.generate = generate_with_reference
    eng.synth('Hello.', {**settings, 'ref': 'sample.wav'}, 7)
    assert eng.model.conds == 'sample.wav'
    eng.synth('Hello.', {**settings, 'ref': None}, 7)
    assert eng.model.conds == 'builtin'

    # without one of its own, a watermarker is made only when `deepen` needs it, and only once
    eng2 = engine()
    eng2.synth('Hello.', settings, 7)
    assert eng2.watermarker is None and seen['perth'] == 0
    eng2.synth('Hello.', {**settings, 'deepen': 0.9}, 7)
    eng2.synth('Hello.', {**settings, 'deepen': 0.9}, 7)
    assert seen['perth'] == 1 and seen['marked'] == 3
