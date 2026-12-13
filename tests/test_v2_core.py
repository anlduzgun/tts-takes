"""Tests for v2 Audio Lab core: Gemini TTS adapter, Keychain/file secrets, notebooks, presets, and zero-TOML config."""

import base64
import io
import json
import os
import sys
import urllib.error
import urllib.request

import numpy as np
import pytest
import soundfile as sf

SRC = os.path.join(os.path.dirname(__file__), '..', 'src')
sys.path.insert(0, SRC)
from tts_takes import config_edit, notebooks, presets, secrets, specs  # noqa: E402
from tts_takes.generate import _load_builtin_engine, list_voices  # noqa: E402
from tts_takes.project import Project  # noqa: E402


@pytest.fixture
def lab_env(tmp_path, monkeypatch):
    monkeypatch.setenv('TTS_TAKES_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TTS_TAKES_SECRET_BACKEND', 'file')
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    monkeypatch.delenv('GOOGLE_API_KEY', raising=False)
    specs._cache.clear()
    return tmp_path


def test_enriched_specs_and_registry(lab_env):
    assert specs.known()[:5] == ['kokoro', 'chatterbox', 'piper', 'qwen3-tts', 'gemini-tts']
    g = specs.find('gemini-tts')
    assert g.provider_type == 'cloud'
    assert g.style_prompt is True
    assert g.runtime['kind'] == 'builtin'
    assert g.specs['turkish'] == 'native'
    assert 'GEMINI_API_KEY' in g.auth['env_vars']

    k = specs.find('kokoro')
    assert k.provider_type == 'local'
    assert k.specs['params'] == '82M'

    previews = specs.registry_previews()
    names = {p['name'] for p in previews}
    assert {'f5-tts-mlx', 'elevenlabs', 'google-cloud-tts'}.issubset(names)
    assert not names & {'qwen3-tts-mlx', 'piper-tts'}  # real catalog engines now (qwen3-tts, piper), not previews

    # Installed engine.toml written by an older v0.4 install inherits [specs] from catalog
    old_dir = lab_env / 'home' / 'engines' / 'kokoro'
    old_dir.mkdir(parents=True)
    (old_dir / 'engine.toml').write_text('name = "kokoro"\ntitle = "Kokoro 82M (ONNX)"\nadapter = "adapter:KokoroEngine"\n')
    specs._cache.clear()
    inherited = specs.find('kokoro')
    assert inherited.specs['params'] == '82M'
    assert inherited.provider_type == 'local'


def test_secrets_file_env_and_preferences(lab_env, monkeypatch):
    st = secrets.provider_status('gemini-tts', ('GEMINI_API_KEY',))
    assert st['configured'] is False and st['masked'] is None

    backend = secrets.set_secret('gemini-tts', 'AIzaSyTestSecretKey9876')
    assert backend == 'file'
    val, src = secrets.get_secret('gemini-tts', ('GEMINI_API_KEY',))
    assert val == 'AIzaSyTestSecretKey9876' and src == 'file'
    st2 = secrets.provider_status('gemini-tts', ('GEMINI_API_KEY',))
    assert st2['configured'] is True and st2['masked'] == 'AIza••••••9876'

    monkeypatch.setenv('GEMINI_API_KEY', 'EnvOverridesStoredKey1234')
    val_env, src_env = secrets.get_secret('gemini-tts', ('GEMINI_API_KEY',))
    assert val_env == 'EnvOverridesStoredKey1234' and src_env == 'env:GEMINI_API_KEY'

    monkeypatch.delenv('GEMINI_API_KEY')
    secrets.delete_secret('gemini-tts')
    assert secrets.get_secret('gemini-tts', ('GEMINI_API_KEY',)) == (None, None)

    prefs = secrets.save_preferences({'theme': 'light', 'cloud_consent': {'gemini-tts': True}})
    assert prefs['theme'] == 'light' and prefs['cloud_consent']['gemini-tts'] is True


def test_gemini_tts_adapter_pcm_and_wav(lab_env, monkeypatch):
    spec = specs.find('gemini-tts')
    voices = list_voices(None, 'gemini-tts')
    assert len(voices) == 30 and 'Charon' in voices and 'Kore' in voices

    eng = _load_builtin_engine(spec)
    with pytest.raises(SystemExit, match='API key is not configured'):
        eng.load()

    secrets.set_secret('gemini-tts', 'AIzaSyDummyKey123456')
    eng.load()  # succeeds once key exists

    # Fake 0.25 s 24 kHz sine wave as raw 16-bit PCM
    t = np.linspace(0, 0.25, 6000, endpoint=False)
    pcm = (0.3 * np.sin(2 * np.pi * 440 * t) * 32767).astype('<i2').tobytes()
    captured = {}

    class FakeResp:
        def __init__(self, payload):
            self._payload = json.dumps(payload).encode('utf-8')

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    def fake_urlopen(req, timeout=None):
        captured['url'] = req.full_url
        captured['key'] = req.get_header('X-goog-api-key')
        captured['body'] = json.loads(req.data.decode('utf-8')) if req.data else None
        if req.method == 'GET':
            return FakeResp({'models': [{'name': 'models/gemini-2.5-flash-preview-tts'}, {'name': 'models/gemini-2.5-flash'}]})
        return FakeResp(
            {
                'candidates': [
                    {
                        'content': {
                            'parts': [
                                {
                                    'inlineData': {
                                        'mimeType': 'audio/L16;codec=pcm;rate=24000',
                                        'data': base64.b64encode(pcm).decode('ascii'),
                                    }
                                }
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
    x, sr = eng.synth(
        'Hello cosmos.',
        {
            'model': 'gemini-2.5-flash-preview-tts',
            'voice': 'Charon',
            'style_prompt': 'Warm documentary narrator',
            'temperature': 0.7,
            'lang': 'en-US',
        },
        seed=7,
    )
    assert sr == 24000 and len(x) == 6000
    assert captured['key'] == 'AIzaSyDummyKey123456'
    assert 'gemini-2.5-flash-preview-tts:generateContent' in captured['url']
    assert captured['body']['generationConfig']['speechConfig']['voiceConfig']['prebuiltVoiceConfig']['voiceName'] == 'Charon'
    assert 'Warm documentary narrator' in captured['body']['contents'][0]['parts'][0]['text']

    # Verify HTTP error surfaces clean message
    def fake_err(req, timeout=None):
        raise urllib.error.HTTPError(
            req.full_url,
            401,
            'Unauthorized',
            {},
            io.BytesIO(json.dumps({'error': {'message': 'API key not valid'}}).encode('utf-8')),
        )

    monkeypatch.setattr(urllib.request, 'urlopen', fake_err)
    with pytest.raises(SystemExit, match='API key not valid'):
        eng.synth('Hi', spec.defaults, seed=1)


def test_presets_and_config_wizard(lab_env):
    p = presets.save_preset(
        'Warm Doc Charon',
        'gemini-tts',
        {'voice': 'Charon', 'style_prompt': 'Calm documentary'},
        description='Main narration voice',
        tags=['doc', 'en'],
    )
    assert len(presets.list_presets()) == 1
    assert p['provider_type'] == 'cloud'

    proj_dir = lab_env / 'film-alpha'
    cfg_path = config_edit.create_project_wizard(
        str(proj_dir),
        title='Film Alpha',
        template='lab',
        takes=[{'name': 'doc-charon', 'engine': 'gemini-tts', 'voice': 'Charon', 'style_prompt': 'Calm'}],
        export_dir=str(lab_env / 'exports' / 'alpha'),
    )
    proj = Project(cfg_path)
    assert proj.cfg['title'] == 'Film Alpha'
    assert proj.export_dir == str(lab_env / 'exports' / 'alpha')
    assert 'doc-charon' in proj.takes
    assert len(notebooks.list_notebooks(proj)) == 1

    proj = config_edit.update_project_settings(proj, {'target_lufs': -16.5, 'pronounce': {'AI': 'A I'}})
    assert proj.target_lufs == -16.5 and proj.pronounce == {'AI': 'A I'}

    proj = config_edit.upsert_cast_profile(proj, {'name': 'fast-kokoro', 'engine': 'kokoro', 'voice': 'am_adam', 'speed': 0.95})
    assert 'fast-kokoro' in proj.takes

    proj = config_edit.delete_cast_profile(proj, 'fast-kokoro')
    assert 'fast-kokoro' not in proj.takes

    presets.delete_preset(p['id'])
    assert presets.list_presets() == []


def test_notebook_run_fork_and_promote(lab_env, monkeypatch):
    proj_dir = lab_env / 'lab-test'
    cfg_path = config_edit.create_project_wizard(str(proj_dir), title='Lab Test', template='lab')
    proj = Project(cfg_path)
    nb = notebooks.list_notebooks(proj)[0]
    full = notebooks.get_notebook(proj, nb['id'])
    cell_id = full['cells'][0]['id']

    # Patch synth_single so we don't need real model weights in unit tests
    def fake_synth(project, engine, text, settings=None, seed=None, out_path=None, **kw):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        sr = 24000
        t = np.linspace(0, 0.5, sr // 2, endpoint=False)
        sf.write(out_path, 0.25 * np.sin(2 * np.pi * 220 * t), sr, subtype='PCM_16')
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
            'created': '2026-12-13T16:15:00',
            'dur': 0.5,
            'lufs': -18.5,
            'peak_db': -12.0,
            'pauses': [],
            'pitch_hz': 220.0,
            'pitch_range_st': 0.0,
            'outline': [0.5] * 20,
        }

    monkeypatch.setattr(notebooks, 'synth_single', fake_synth)
    notebooks.update_cell(
        proj,
        nb['id'],
        cell_id,
        {
            'text': 'Light travels across [[empty]] space.',
            'targets': [
                {'id': 't1', 'label': 'Gemini Charon', 'engine': 'gemini-tts', 'settings': {'voice': 'Charon'}, 'seed': 7}
            ],
        },
    )
    created = notebooks.run_cell(proj, nb['id'], cell_id)
    assert len(created) == 1
    out_id = created[0]['id']
    assert os.path.exists(proj.file(created[0]['file']))
    # Notebook audio must never bleed into script store.takes()
    assert proj.store.takes() == {}

    forked = notebooks.fork_output(proj, nb['id'], cell_id, out_id, settings={'temperature': 1.3}, label='Warmer')
    assert forked['parent'] == out_id

    notebooks.update_output(proj, nb['id'], cell_id, forked['id'], starred=True, note='Best pacing')
    reloaded = notebooks.get_notebook(proj, nb['id'])
    outs = reloaded['cells'][0]['outputs']
    assert len(outs) == 2 and outs[1]['starred'] is True and outs[1]['note'] == 'Best pacing'

    promoted = notebooks.promote_to_script(proj, nb['id'], cell_id, output_id=forked['id'])
    proj2 = Project(cfg_path)
    assert len(proj2.lines) == 1 and proj2.lines[0]['id'] == promoted['line']
    assert proj2.store.picks().get(promoted['line']) == promoted['take']
