"""Integration tests for the FastAPI Audio Lab v2 backend (in-process via TestClient)."""

import base64
import io
import json
import os
import stat
import subprocess
import sys
import time
import urllib.request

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


def test_only_the_studio_page_may_change_things(client, monkeypatch):
    from tts_takes.api import app as studio

    tc, tmp = client
    here = {'Host': 'localhost:8765'}

    def mkdir(name, **headers):
        return tc.post('/api/fs/mkdir', json={'parent': str(tmp), 'name': name}, headers={**here, **headers}).status_code

    assert mkdir('same', Origin='http://localhost:8765') == 200
    assert mkdir('different-protocol', Origin='https://localhost:8765') == 403
    assert not (tmp / 'different-protocol').exists()
    assert mkdir('none') == 200  # not a web page (curl, scripts)
    # another page on this computer: another port, the other loopback name, a file or a sandboxed frame
    assert mkdir('other-port', Origin='http://localhost:3000') == 403
    assert mkdir('other-name', Origin='http://127.0.0.1:8765') == 403
    assert mkdir('null', Origin='null') == 403
    assert not any((tmp / n).exists() for n in ('other-port', 'other-name', 'null'))
    # the Vite dev server passes the Host of its own page on
    vite = {'Host': 'localhost:5173', 'Origin': 'http://localhost:5173'}
    assert tc.post('/api/fs/mkdir', json={'parent': str(tmp), 'name': 'vite'}, headers=vite).status_code == 200
    ipv6 = {'Host': '[::1]:8765', 'Origin': 'http://[::1]:8765'}
    assert tc.post('/api/fs/mkdir', json={'parent': str(tmp), 'name': 'v6'}, headers=ipv6).status_code == 200

    # outside the tests "testserver" is no local name: a network's DNS could point it here (DNS rebinding)
    monkeypatch.setattr(studio, 'LOCAL_HOSTS', studio.LOCAL_HOSTS - {'testserver'})
    assert tc.get('/api/fs/browse', headers={'Host': 'testserver:8765'}).status_code == 403
    assert tc.get('/api/fs/browse', headers=here).status_code == 200


def test_outside_the_tests_testserver_is_no_local_name(tmp_path):
    """conftest.py lets TestClient's "testserver" in, so only a fresh interpreter sees the studio as it ships."""
    code = (
        'from fastapi.testclient import TestClient\n'
        'from tts_takes.api.app import LOCAL_HOSTS, create_app\n'
        'print(sorted(LOCAL_HOSTS))\n'
        'app = create_app(watch_external=False)\n'
        'tc = TestClient(app)\n'
        "here = {'Host': 'localhost:8765'}\n"
        "print(tc.get('/api/projects').status_code, tc.get('/api/projects', headers=here).status_code)\n"
        "link = '/api/session?token=' + app.state.access_token + '&next=/api/projects'\n"
        'signed = tc.get(link, headers=here, follow_redirects=False)\n'
        "cookie = {**here, 'Cookie': signed.headers['set-cookie'].split(';')[0]}\n"
        "codes = [tc.get(p, headers=h).status_code for p, h in (('/api/projects', cookie), ('/healthz', here))]\n"
        'print(signed.status_code, *codes)\n'
    )
    env = {**os.environ, 'TTS_TAKES_HOME': str(tmp_path), 'PYTHONPATH': os.pathsep.join([SRC, os.environ.get('PYTHONPATH', '')])}
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env, check=True).stdout.split('\n')
    # as shipped: "testserver" is no local name, and nothing but /healthz answers without the studio's link
    assert out[:3] == ["['127.0.0.1', '[::1]', 'localhost']", '403 401', '303 200 200']


def test_https_studio_uses_request_scheme(client):
    tc, _ = client
    url = '/api/hub/providers/gemini-tts/consent'
    with TestClient(tc.app, base_url='https://localhost') as https:
        for origin in ('https://localhost', 'https://localhost:443'):
            assert https.post(url, json={'consent': False}, headers={'Origin': origin}).is_success
        wrong = https.post(url, json={'consent': True}, headers={'Origin': 'http://localhost'})
        assert wrong.status_code == 403


def test_provider_key_replace_requires_verified_keychain_write(client, monkeypatch):
    from tts_takes import secrets

    tc, tmp = client
    provider = '/api/hub/providers/gemini-tts'
    monkeypatch.setattr(secrets, '_use_keychain', lambda: True)
    monkeypatch.setattr(secrets, '_keychain_get', lambda name: 'old-dummy-key')
    monkeypatch.setattr(secrets, '_keychain_set', lambda name, value: False)
    response = tc.post(provider + '/secret', json={'api_key': 'new-dummy-key', 'consent': True})
    assert response.status_code == 400 and 'Keychain' in response.text
    assert 'new-dummy-key' not in response.text and 'old-dummy-key' not in response.text
    assert not (tmp / 'home' / 'secrets.json').exists()
    assert not tc.get(provider + '/status').json()['consent']
    assert secrets.get_secret('gemini-tts') == ('old-dummy-key', 'keychain')


def test_verified_keychain_replacement_clears_old_file_entry(client, monkeypatch):
    from tts_takes import secrets

    tc, _ = client
    provider = '/api/hub/providers/gemini-tts'
    secrets.set_secret('gemini-tts', 'previous-dummy-key')
    secrets.set_secret('other', 'unrelated')
    key = 'updated-dummy-key'
    monkeypatch.setattr(secrets, '_use_keychain', lambda: True)
    monkeypatch.setattr(secrets, '_keychain_get', lambda name: key)
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kw: subprocess.CompletedProcess([], 0))
    response = tc.post(provider + '/secret', json={'api_key': key, 'consent': True})
    assert response.status_code == 200 and key not in response.text
    assert response.json()['status']['source'] == response.json()['storage'] == 'keychain'
    assert secrets._file_read() == {'other': 'unrelated'}


def test_env_key_is_not_silently_overridden(client, monkeypatch):
    tc, tmp = client
    monkeypatch.setenv('GOOGLE_API_KEY', 'environment-test-key')
    result = tc.post('/api/hub/providers/gemini-tts/secret', json={'api_key': 'new-test-key', 'consent': True})
    assert result.status_code == 400 and 'GOOGLE_API_KEY' in result.text
    assert not (tmp / 'home' / 'secrets.json').exists()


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


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX file permissions')
def test_linux_cloud_key_to_notebook_audio(client, monkeypatch):
    """Use the real key resolver, notebook and cloud adapter. Only the provider HTTP response is simulated."""
    tc, root = client
    monkeypatch.delenv('TTS_TAKES_SECRET_BACKEND')
    monkeypatch.setattr(sys, 'platform', 'linux')
    provider = '/api/hub/providers/gemini-tts'
    key = 'dummy-api-key-for-test-only'
    requests = []

    def respond(req, timeout):
        requests.append((req.method, req.get_header('X-goog-api-key')))
        if req.method == 'GET':
            payload = {'models': [{'name': 'models/gemini-test-tts'}]}
        else:
            pcm = (np.sin(np.arange(12000) * 0.1) * 16000).astype('<i2').tobytes()
            audio = {'data': base64.b64encode(pcm).decode(), 'mimeType': 'audio/L16;rate=24000'}
            payload = {'candidates': [{'content': {'parts': [{'inlineData': audio}]}}]}
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(urllib.request, 'urlopen', respond)
    assert tc.get(provider + '/status').json()['preferred_storage'] == 'file'
    saved = tc.post(provider + '/secret', json={'api_key': key, 'consent': False})
    assert saved.json()['storage'] == 'file' and key not in saved.text
    assert stat.S_IMODE((root / 'home' / 'secrets.json').stat().st_mode) == 0o600
    project = root / 'studio'
    config = {
        'folder': str(project),
        'title': 'Linux cloud',
        'template': 'lab',
        'takes': [{'name': 'test', 'engine': 'gemini-tts', 'voice': 'Charon'}],
    }
    pid = tc.post('/api/projects/create', json=config).json()['id']
    base = f'/api/projects/{pid}'
    nid = tc.get(base).json()['notebooks'][0]['id']
    nb = tc.get(f'{base}/notebooks/{nid}').json()['notebook']
    run = f'{base}/notebooks/{nid}/cells/{nb["cells"][0]["id"]}/run'
    denied = tc.post(run, json={})
    assert denied.status_code == 400 and 'consent' in denied.text and not requests
    tc.post(provider + '/consent', json={'consent': True})
    assert tc.post(provider + '/test', json={}).json()['ok']
    job = _wait_job(tc, tc.post(run, json={}).json()['id'])
    assert job['status'] == 'done', job
    assert requests == [('GET', key), ('POST', key)]
    audio = tc.get(f'{base}/audio/{job["result"][0]["file"]}')
    assert audio.content.startswith(b'RIFF')
    assert all(key.encode() not in f.read_bytes() for f in project.rglob('*') if f.is_file())
    assert not tc.delete(provider + '/secret').json()['status']['configured']


@pytest.mark.parametrize('opener', ['xdg-open', 'gio'])
def test_linux_open_folder(client, monkeypatch, opener):
    tc, root = client
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setenv('WAYLAND_DISPLAY', 'wayland-0')
    monkeypatch.setattr('shutil.which', lambda name: f'/usr/bin/{name}' if name == opener else None)
    calls = []
    monkeypatch.setattr(subprocess, 'run', lambda cmd, **kwargs: calls.append(cmd))
    clip = root / 'a take.wav'
    clip.touch()
    for path in (clip, root):
        assert tc.post('/api/fs/reveal', json={'path': str(path)}).json()['ok']
    expected = ['/usr/bin/xdg-open', str(root)] if opener == 'xdg-open' else ['/usr/bin/gio', 'open', str(root)]
    assert calls == [expected, expected]
    monkeypatch.delenv('WAYLAND_DISPLAY')
    monkeypatch.delenv('DISPLAY', raising=False)
    error = tc.post('/api/fs/reveal', json={'path': str(clip)})
    assert error.status_code == 503 and str(root) in error.json()['detail'] and len(calls) == 2


def test_macos_open_folder_never_starts_an_app(client, monkeypatch):
    tc, root = client
    monkeypatch.setattr(sys, 'platform', 'darwin')
    calls = []
    monkeypatch.setattr(subprocess, 'run', lambda cmd, **kwargs: calls.append(cmd))
    app = root / 'Calculator.app'
    (app / 'Contents').mkdir(parents=True)
    clip = root / 'a take.wav'
    clip.touch()
    for path in (root, clip, app):
        assert tc.post('/api/fs/reveal', json={'path': str(path)}).json()['ok']
    assert calls == [['open', str(root)], ['open', '-R', str(clip)], ['open', '-R', str(app)]]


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

    proj_dir = tmp_path / 'Ses çalışma [01]'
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
    assert any(d['name'] == proj_dir.name and d['is_project'] for d in br['dirs'])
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


def test_keychain_key_never_on_the_command_line(monkeypatch):
    from tts_takes import secrets

    store, argvs = {}, []

    def fake_security(cmd, input=None, **kwargs):
        argvs.append(cmd)
        if cmd[1:] == ['-i']:
            words = input.split()
            store[words[words.index('-s') + 1]] = words[words.index('-w') + 1]
            return subprocess.CompletedProcess(cmd, 0, '', '')
        if cmd[1] == 'find-generic-password':
            val = store.get(cmd[cmd.index('-s') + 1])
            return subprocess.CompletedProcess(cmd, 0 if val else 44, (val or '') + '\n', '')
        raise AssertionError(cmd)

    monkeypatch.setattr(subprocess, 'run', fake_security)
    key = 'AIzaSyTestKey_0123-xyz'
    assert secrets._keychain_set('gemini-tts', key)
    assert store == {'tts-takes.gemini-tts': key}
    assert all(key not in arg for cmd in argvs for arg in cmd)  # what `ps` shows
    # Invalid entries cannot be sent to the interactive Keychain command.
    assert not secrets._keychain_set('gemini-tts', 'with space')
    assert not secrets._keychain_set('bad name', key)
    # `security -i` exits with 0 even when it failed: only a key that reads back counts
    monkeypatch.setattr(secrets, '_keychain_get', lambda provider: None)
    assert not secrets._keychain_set('gemini-tts', key)


def test_no_other_page_may_frame_or_load_the_studio(client):
    from tts_takes.api.app import SECURITY_HEADERS

    tc, tmp = client
    for path in ('/', '/api/projects', '/api/nope'):  # the page, the API, a 404
        r = tc.get(path)
        assert {k: r.headers.get(k) for k in SECURITY_HEADERS} == SECURITY_HEADERS
        assert "frame-ancestors 'none'" in r.headers['content-security-policy'] and r.headers['x-frame-options'] == 'DENY'
        assert 'unsafe' not in r.headers['content-security-policy']
    assert tc.get('/api/projects').headers['cache-control'] == 'no-store'
    refused = tc.get('/api/projects', headers={'Host': 'evil.example'})
    assert refused.status_code == 403 and refused.headers['x-frame-options'] == 'DENY'  # refusals carry them too
    assert 'openapi' not in tc.get('/openapi.json').text  # no description of the API to read

    def fetch(path, site, mode, dest, method='GET', **headers):
        meta = {'Sec-Fetch-Site': site, 'Sec-Fetch-Mode': mode, 'Sec-Fetch-Dest': dest, **headers}
        return tc.request(method, path, headers=meta, json={'parent': str(tmp), 'name': dest}).status_code

    assert fetch('/', 'none', 'navigate', 'document') == 200  # the address typed in
    assert fetch('/', 'cross-site', 'navigate', 'document') == 200  # a link from another site opens a tab
    assert fetch('/api/projects', 'same-origin', 'cors', 'empty') == 200  # the studio's own page
    assert fetch('/', 'cross-site', 'navigate', 'iframe') == 403  # framed by another site
    assert fetch('/', 'same-site', 'navigate', 'iframe') == 403  # framed by another port on this computer
    assert fetch('/api/projects', 'same-site', 'no-cors', 'audio') == 403  # <audio src> on another local page
    assert fetch('/api/projects', 'cross-site', 'cors', 'empty') == 403
    # a form another site posts here navigates too, but changes nothing
    evil = {'Origin': 'https://evil.example'}
    assert fetch('/api/fs/mkdir', 'cross-site', 'navigate', 'document', method='POST', **evil) == 403
    assert fetch('/api/fs/mkdir', 'same-site', 'navigate', 'document', method='POST') == 403
    assert not (tmp / 'document').exists()


def test_a_request_body_is_bounded_before_it_is_read(client, monkeypatch):
    """A body larger than its route accepts, or of no declared length, is refused before the server reads it; a
    reference clip goes to disk as it arrives, and one that turns out too large leaves nothing behind."""
    from tts_takes.api import routes_fs

    tc, tmp = client
    folder = tmp / 'proj'
    pid = tc.post('/api/projects/create', json={'folder': str(folder), 'title': 'Limits', 'template': 'lab'}).json()['id']
    up = f'/api/projects/{pid}/refs/upload'
    clip = ('voice.wav', b'RIFF' + b'\0' * 2000, 'audio/wav')

    huge = tc.post(up, files={'file': clip}, headers={'Content-Length': str(60 * 1024 * 1024)})
    assert huge.status_code == 413 and '50 MB' in huge.json()['detail']
    big_json = tc.post(
        '/api/fs/mkdir', content=b'{"parent": "' + b'x' * (1024 * 1024) + b'"}', headers={'Content-Type': 'application/json'}
    )
    assert big_json.status_code == 413
    chunked = tc.post('/api/fs/mkdir', content=iter([b'{"parent": "', str(tmp).encode(), b'", "name": "c"}']))
    assert chunked.status_code == 411 and not (tmp / 'c').exists()
    assert tc.post(up, files={'file': clip}).status_code == 200  # a clip of a sensible size

    monkeypatch.setattr(routes_fs, 'MAX_REF_BYTES', 1000)  # a body that is larger than it said, cut off while saved
    assert tc.post(up, files={'file': ('long.wav', b'\0' * 5000, 'audio/wav')}).status_code == 413
    assert sorted(os.listdir(folder / 'refs')) == ['voice.wav']


def test_every_changing_method_needs_the_studio_origin(client):
    """PUT, PATCH and DELETE from another origin are refused like POST, also from a client that sends no Fetch
    Metadata (an older browser), and change nothing."""
    tc, tmp = client
    folder = tmp / 'proj'
    pid = tc.post('/api/projects/create', json={'folder': str(folder), 'title': 'Origins', 'template': 'lab'}).json()['id']
    assert (
        tc.post(f'/api/projects/{pid}/refs/upload', files={'file': ('v.wav', b'RIFF' + b'\0' * 64, 'audio/wav')}).status_code
        == 200
    )
    evil = {'Origin': 'http://localhost:9999'}  # another program's page on this computer
    for method, path in (
        ('DELETE', f'/api/projects/{pid}/refs/v.wav'),
        ('DELETE', f'/api/projects/{pid}'),
        ('PATCH', '/api/preferences'),
        ('PUT', '/api/preferences'),
    ):
        r = tc.request(method, path, headers=evil, json={'default_parent': str(tmp)})
        assert r.status_code == 403 and 'cross-origin' in r.json()['error'], (method, path)
    assert (folder / 'refs' / 'v.wav').exists()
    assert pid in {p['id'] for p in tc.get('/api/projects').json()['projects']}


def test_only_a_browser_signed_in_with_the_link_gets_in(client, monkeypatch):
    """Another account on this computer, or a container that reaches the port, sends requests without the browser
    checks: the studio's link (a new secret each start) is what they do not have."""
    from tts_takes.api import access

    monkeypatch.setattr(access, 'REQUIRED', True)
    tc, tmp = client
    token = tc.app.state.access_token
    assert len(token) >= 40
    no = tc.get('/', follow_redirects=False)
    assert no.status_code == 401 and 'tts-takes listen' in no.text and no.headers['x-frame-options'] == 'DENY'
    api = tc.get('/api/projects')
    assert api.status_code == 401 and api.json()['tts_takes'] is True
    assert tc.get('/healthz').json() == {'tts_takes': True}  # all a stranger learns
    assert tc.post('/api/fs/mkdir', json={'parent': str(tmp), 'name': 'x'}).status_code == 401
    assert not (tmp / 'x').exists()

    assert tc.get('/api/session', params={'token': 'guess'}, follow_redirects=False).status_code == 401
    assert tc.get('/api/session', params={'token': token[:-1]}, follow_redirects=False).status_code == 401
    assert tc.post('/api/session', params={'token': token}).status_code == 401  # a link, never a form
    signed = tc.get('/api/session', params={'token': token, 'next': '/projects/abc'}, follow_redirects=False)
    assert signed.status_code == 303 and signed.headers['location'] == '/projects/abc'
    cookie = signed.headers['set-cookie']
    assert cookie.startswith(f'tts_takes_80={token};') and 'HttpOnly' in cookie and 'SameSite=strict' in cookie
    for elsewhere in ('//evil.example/', 'https://evil.example/', '/\\evil.example', 'x'):  # only this site's paths
        r = tc.get('/api/session', params={'token': token, 'next': elsewhere}, follow_redirects=False)
        assert r.headers['location'] == '/', elsewhere

    tc.cookies.clear()
    mine = {'Cookie': f'tts_takes_80={token}'}
    assert tc.get('/api/projects', headers=mine).status_code == 200
    assert tc.get('/', headers=mine).status_code == 200
    assert tc.get('/api/projects', headers={'Cookie': f'tts_takes_80={token}x'}).status_code == 401
    other_port = {'Host': 'testserver:9999', 'Cookie': f'tts_takes_80={token}'}  # one cookie per studio
    assert tc.get('/api/projects', headers=other_port).status_code == 401
    assert create_app().state.access_token != token  # a new one each start


def test_the_studio_forgets_its_link_when_it_stops(tmp_path, monkeypatch):
    """serve_studio removes its token file in the server's own shutdown, which runs on Ctrl+C and on SIGTERM alike
    (uvicorn then ends the process by that signal, past any `finally`)."""
    from tts_takes.api import access

    monkeypatch.setenv('TTS_TAKES_RUN', str(tmp_path / 'run'))
    access.save_token(8901, 'old-secret')
    done = []
    with TestClient(
        create_app(watch_external=False, on_shutdown=[lambda: access.forget_token(8901, 'old-secret'), lambda: done.append(1)])
    ):
        assert access.read_token(8901) == 'old-secret'
    assert done and access.read_token(8901) is None
