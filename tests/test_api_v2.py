"""Integration tests for the FastAPI Audio Lab v2 backend (in-process via TestClient)."""

import io
import os
import sys
import time

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

SRC = os.path.join(os.path.dirname(__file__), '..', 'src')
sys.path.insert(0, SRC)
from tts_takes import notebooks, specs  # noqa: E402
from tts_takes.api.app import create_app  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('TTS_TAKES_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TTS_TAKES_SECRET_BACKEND', 'file')
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    monkeypatch.delenv('GOOGLE_API_KEY', raising=False)
    specs._cache.clear()
    app = create_app()
    return TestClient(app), tmp_path


def _wait_job(tc: TestClient, job_id: str, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        jobs = tc.get('/api/jobs').json()['jobs']
        job = next((j for j in jobs if j['id'] == job_id), None)
        if job and job['status'] in ('done', 'failed'):
            return job
        time.sleep(0.05)
    raise AssertionError(f'job {job_id} did not finish')


def test_localhost_security_guards(client):
    tc, _ = client
    r = tc.get('/api/projects', headers={'Host': 'evil.example'})
    assert r.status_code == 403
    r2 = tc.post('/api/presets', json={'name': 'x', 'engine': 'kokoro'}, headers={'Origin': 'https://evil.example'})
    assert r2.status_code == 403


def test_model_hub_and_provider_secrets(client):
    tc, _ = client
    r = tc.get('/api/hub/engines')
    assert r.status_code == 200
    engines = {e['name']: e for e in r.json()['engines']}
    assert 'kokoro' in engines and 'chatterbox' in engines and 'gemini-tts' in engines
    assert 'qwen3-tts' in engines and 'piper' in engines and 'elevenlabs' in engines
    assert engines['gemini-tts']['provider_type'] == 'cloud'
    assert len(engines['gemini-tts']['voices']) == 30
    assert engines['gemini-tts']['auth_status']['configured'] is False

    # Save Gemini API key & consent; raw key must never appear in response
    r_save = tc.post(
        '/api/hub/providers/gemini-tts/secret',
        json={'api_key': 'AIzaSyTestKeySecret9999', 'consent': True},
    )
    assert r_save.status_code == 200
    assert 'AIzaSyTestKeySecret9999' not in r_save.text
    assert r_save.json()['status']['masked'] == 'AIza••••••9999'
    assert r_save.json()['status']['consent'] is True

    # Install requires explicit confirmation
    r_no_confirm = tc.post('/api/hub/engines/kokoro/install', json={'confirm': False})
    assert r_no_confirm.status_code == 400

    # Delete secret
    r_del = tc.delete('/api/hub/providers/gemini-tts/secret')
    assert r_del.status_code == 200 and r_del.json()['status']['configured'] is False


def test_project_notebook_range_audio_refs_and_export(client, monkeypatch):
    tc, tmp_path = client
    tc.post('/api/hub/providers/gemini-tts/secret', json={'api_key': 'AIzaSyTestKeySecret9999', 'consent': True})

    # Fake synthesis for notebook runs
    def fake_synth(project, engine, text, settings=None, seed=None, out_path=None, **kw):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        sr = 24000
        t = np.linspace(0, 0.4, int(sr * 0.4), endpoint=False)
        sf.write(out_path, 0.25 * np.sin(2 * np.pi * 330 * t), sr, subtype='PCM_16')
        return {
            'engine': engine,
            'provider_type': specs.find(engine).provider_type,
            'settings': settings or {},
            'seed': seed or 7,
            'text': text.replace('[[', '').replace(']]', ''),
            'source_text': text,
            'phonemes': None,
            'emphasis': {},
            'by': 'notebook',
            'created': '2026-12-13T16:25:00',
            'dur': 0.4,
            'lufs': -18.0,
            'peak_db': -12.0,
            'pauses': [],
            'pitch_hz': 330.0,
            'pitch_range_st': 0.0,
            'outline': [0.4] * 24,
        }

    monkeypatch.setattr(notebooks, 'synth_single', fake_synth)

    proj_dir = tmp_path / 'cosmos-film'
    export_dir = tmp_path / 'cosmos-export'
    r_new = tc.post(
        '/api/projects/create',
        json={
            'folder': str(proj_dir),
            'title': 'Cosmos Episode 1',
            'template': 'lab',
            'export_dir': str(export_dir),
            'takes': [{'name': 'gemini-charon', 'engine': 'gemini-tts', 'voice': 'Charon', 'style_prompt': 'Warm'}],
        },
    )
    assert r_new.status_code == 200
    pid = r_new.json()['id']

    # Project listing & snapshot
    lst = tc.get('/api/projects').json()
    assert lst['tts_takes'] is True and len(lst['projects']) == 1
    snap = tc.get(f'/api/projects/{pid}').json()
    assert snap['title'] == 'Cosmos Episode 1' and len(snap['notebooks']) == 1
    nid = snap['notebooks'][0]['id']

    # Upload a reference WAV clip
    buf = io.BytesIO()
    sf.write(buf, np.zeros(2400, dtype=np.float32), 24000, format='WAV', subtype='PCM_16')
    buf.seek(0)
    r_up = tc.post(f'/api/projects/{pid}/refs/upload', files={'file': ('host_voice.wav', buf, 'audio/wav')})
    assert r_up.status_code == 200 and r_up.json()['rel'] == 'refs/host_voice.wav'

    # Run notebook synth cell & stream audio with HTTP 206 Byte Range
    nb = tc.get(f'/api/projects/{pid}/notebooks/{nid}').json()['notebook']
    cid = nb['cells'][0]['id']
    job = tc.post(f'/api/projects/{pid}/notebooks/{nid}/cells/{cid}/run', json={}).json()
    finished = _wait_job(tc, job['id'])
    assert finished['status'] == 'done', finished
    out = finished['result'][0]

    r_rng = tc.get(f'/api/projects/{pid}/audio/{out["file"]}', headers={'Range': 'bytes=0-127'})
    assert r_rng.status_code == 206
    assert r_rng.headers['content-range'].startswith('bytes 0-127/')
    assert len(r_rng.content) == 128

    # Promote to script and export to custom export_dir
    r_prom = tc.post(f'/api/projects/{pid}/notebooks/{nid}/cells/{cid}/promote', json={'output_id': out['id']})
    assert r_prom.status_code == 200
    r_exp = tc.post(f'/api/projects/{pid}/export', json={'apply_gain': True})
    assert r_exp.status_code == 200 and r_exp.json()['count'] == 1
    assert os.path.isfile(export_dir / 'manifest.json')

    # Safe folder browse & presets
    br = tc.get('/api/fs/browse', params={'path': str(tmp_path)}).json()
    assert any(d['name'] == 'cosmos-film' and d['is_project'] for d in br['dirs'])
    pr = tc.post('/api/presets', json={'name': 'Doc Voice', 'engine': 'gemini-tts', 'settings': {'voice': 'Kore'}}).json()
    assert len(tc.get('/api/presets').json()['presets']) == 1
    assert tc.delete(f'/api/presets/{pr["preset"]["id"]}').status_code == 200


def test_timed_feedback_survives_promotion_and_reaches_agents(client):
    from tts_takes import mcp
    from tts_takes.project import Project

    tc, tmp = client
    folder = tmp / 'review'
    pid = tc.post('/api/projects/create', json={'folder': str(folder), 'title': 'Review', 'template': 'lab'}).json()['id']
    p = Project(folder / 'tts-takes.toml')
    source = {
        'id': 'take1',
        'label': 'Main',
        'engine': 'kokoro',
        'dur': 2,
        'lufs': -18,
        'created': 'now',
        'file': 'audio/_nb_review/c1/take1.wav',
        'note': 'Good pacing',
        'text': 'Check this.',
    }
    os.makedirs(os.path.dirname(p.file(source['file'])))
    sf.write(p.file(source['file']), np.zeros(48000), 24000)
    notebooks.create_notebook(p, 'Review', cells=[{'id': 'c1', 'kind': 'synth', 'text': 'Check this.', 'outputs': [source]}])
    url = f'/api/projects/{pid}/region-note'
    target = {'notebook': 'review', 'cell': 'c1', 'output': 'take1'}
    late = {'target': target, 'start_s': 1.2, 'end_s': 1.6, 'text': 'Softer'}
    rid = tc.post(url, json=late).json()['regions'][0]['id']
    early = dict(late, start_s=0, end_s=0.235, text='  Nefes  ')
    ranges = tc.post(url, json=early).json()['regions']
    assert [r['text'] for r in ranges] == ['Nefes', 'Softer']
    for patch in [
        {'text': ' '},
        {'start_s': -1},
        {'end_s': 1.2},
        {'end_s': 1.21},
        {'end_s': 2.01},
        {'delete': True},
        {'id': 'missing'},
    ]:
        assert tc.post(url, json={**late, **patch}).status_code == 400
    edited = tc.post(url, json=dict(late, id=rid, text='Fade out')).json()['regions']
    assert edited[1]['id'] == rid
    assert edited[1]['text'] == 'Fade out'
    saved = tc.get(f'/api/projects/{pid}/notebooks/review').json()['notebook']['cells'][0]['outputs'][0]
    assert saved['regions'] == edited and saved['note'] == 'Good pacing'
    res = notebooks.promote_to_script(p, 'review', 'c1', 'take1')
    line, take = res['line'], res['take']
    script = {'line': line, 'variant': take, 'created': 'now'}
    data = tc.get(f'/api/projects/{pid}').json()
    assert data['files'][line][take]['regions'] == edited
    assert tc.post(url, json=dict(early, target=dict(script, created='old'))).status_code == 400
    assert tc.post(url, json=dict(early, target=dict(script, variant='../take1'))).status_code == 400
    removed = tc.post(url, json={'target': script, 'id': rid, 'delete': True}).json()
    assert removed['regions'] == edited[:1]
    assert 'Nefes' in (folder / 'lines' / f'{line}.md').read_text()
    p = Project(p.config_path)
    p.store.rename_take(line, take, 'archived')
    feedback = mcp.call(p, 'listening_notes', {})['takes']
    assert len(feedback) == 2
    assert feedback[0]['take'] == 'archived' and feedback[0]['regions'] == edited[:1]
    assert feedback[1]['file'] == source['file'] and feedback[1]['regions'] == edited
    assert feedback[1]['note'] == source['note']
