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
