"""Google AI Studio / Gemini TTS adapter.

Synthesizes speech via the Gemini API `generateContent` endpoint with `responseModalities: ["AUDIO"]`.
Uses Python stdlib HTTP + NumPy/SoundFile so it works out of the box with zero extra heavyweight installs.
API keys are read from environment variables (`GEMINI_API_KEY`, `GOOGLE_API_KEY`) or local key storage via `tts_takes.secrets`.
"""

import base64
import io
import json
import os
import re
import urllib.error
import urllib.request

import numpy as np
import soundfile as sf
from tts_takes_engine import Engine

API_BASE = 'https://generativelanguage.googleapis.com/v1beta'

# All 30 official Gemini prebuilt voices with concise delivery traits.
VOICES = [
    ('Zephyr', 'Bright'),
    ('Puck', 'Upbeat'),
    ('Charon', 'Informative'),
    ('Kore', 'Firm'),
    ('Fenrir', 'Excitable'),
    ('Leda', 'Youthful'),
    ('Orus', 'Firm'),
    ('Aoede', 'Breezy'),
    ('Callirrhoe', 'Easy-going'),
    ('Autonoe', 'Bright'),
    ('Enceladus', 'Breathy'),
    ('Iapetus', 'Clear'),
    ('Umbriel', 'Easy-going'),
    ('Algieba', 'Smooth'),
    ('Despina', 'Smooth'),
    ('Erinome', 'Clear'),
    ('Algenib', 'Gravelly'),
    ('Rasalgethi', 'Informative'),
    ('Laomedeia', 'Upbeat'),
    ('Achernar', 'Soft'),
    ('Alnilam', 'Firm'),
    ('Schedar', 'Even'),
    ('Gacrux', 'Mature'),
    ('Pulcherrima', 'Forward'),
    ('Achird', 'Friendly'),
    ('Zubenelgenubi', 'Casual'),
    ('Vindemiatrix', 'Gentle'),
    ('Sadachbia', 'Lively'),
    ('Sadaltager', 'Knowledgeable'),
    ('Sulafat', 'Warm'),
]

VOICE_META = {name: trait for name, trait in VOICES}


def _resolve_api_key(options=None):
    if options and options.get('api_key'):
        return str(options['api_key']).strip()
    for var in ('GEMINI_API_KEY', 'GOOGLE_API_KEY'):
        val = (os.environ.get(var) or '').strip()
        if val:
            return val
    try:
        from tts_takes.secrets import get_secret

        val, _ = get_secret('gemini-tts', ('GEMINI_API_KEY', 'GOOGLE_API_KEY'))
        if val:
            return val
    except Exception:
        pass
    return None


def _api_error(err):
    raw = ''
    try:
        raw = err.read().decode('utf-8', errors='replace')
        data = json.loads(raw)
        msg = (data.get('error') or {}).get('message')
        if msg:
            return f'Gemini API error ({err.code}): {msg}'
    except Exception:
        pass
    return f'Gemini API error ({err.code}): {raw[:240] or err.reason}'


def test_connection(api_key=None, timeout=15):
    """Verify the Gemini API key and list available TTS models accessible to this key."""
    key = (api_key or '').strip() or _resolve_api_key()
    if not key:
        return {'ok': False, 'error': 'No Gemini API key configured. Add one in Model Hub or set GEMINI_API_KEY.', 'models': []}
    url = f'{API_BASE}/models?pageSize=100'
    req = urllib.request.Request(url, headers={'x-goog-api-key': key}, method='GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        return {'ok': False, 'error': _api_error(e), 'models': []}
    except Exception as e:
        return {'ok': False, 'error': f'Could not reach Gemini API: {e}', 'models': []}
    names = []
    for m in data.get('models') or []:
        mid = (m.get('name') or '').removeprefix('models/')
        if 'tts' in mid.lower():
            names.append(mid)
    return {'ok': True, 'models': sorted(names), 'total_models': len(data.get('models') or [])}


def _decode_audio(data_b64, mime_type):
    raw = base64.b64decode(data_b64)
    if raw[:4] == b'RIFF':
        x, sr = sf.read(io.BytesIO(raw), dtype='float32', always_2d=True)
        return x.mean(1), int(sr)
    m = re.search(r'rate=(\d+)', mime_type or '')
    sr = int(m.group(1)) if m else 24000
    if len(raw) % 2 == 1:
        raw = raw[:-1]
    pcm = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768.0
    return pcm, sr


def _build_prompt(text, style_prompt=None, lang=None):
    cues = []
    if lang:
        cues.append(f'Speak in {lang}.')
    if style_prompt and style_prompt.strip():
        cues.append(style_prompt.strip())
    if not cues:
        return text
    direction = ' '.join(cues).rstrip(':')
    return f'{direction}:\n{text}'


class GeminiTTSEngine(Engine):
    name = 'gemini-tts'

    def list_voices(self):
        return [name for name, _ in VOICES]

    def load(self):
        if not _resolve_api_key(self.options):
            raise SystemExit(
                'Google AI Studio API key is not configured. Open Model Hub -> Cloud Providers to connect Gemini TTS, '
                'or set GEMINI_API_KEY.'
            )

    def synth(self, text, settings, seed, phonemes=None):
        api_key = _resolve_api_key(self.options)
        if not api_key:
            raise SystemExit(
                'Google AI Studio API key is not configured. Connect it in Model Hub -> Cloud Providers or set GEMINI_API_KEY.'
            )
        model = (settings.get('model') or 'gemini-2.5-flash-preview-tts').strip()
        voice = (settings.get('voice') or 'Charon').strip()
        style_prompt = settings.get('style_prompt') or ''
        lang = settings.get('lang') or ''
        temperature = float(settings.get('temperature', 1.0))

        prompt_text = _build_prompt(text, style_prompt=style_prompt, lang=lang)
        payload = {
            'contents': [{'parts': [{'text': prompt_text}]}],
            'generationConfig': {
                'responseModalities': ['AUDIO'],
                'temperature': temperature,
                'speechConfig': {'voiceConfig': {'prebuiltVoiceConfig': {'voiceName': voice}}},
            },
        }
        url = f'{API_BASE}/models/{model}:generateContent'
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode('utf-8'),
            headers={'Content-Type': 'application/json', 'x-goog-api-key': api_key},
            method='POST',
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                body = json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            raise SystemExit(_api_error(e)) from None
        except Exception as e:
            raise SystemExit(f'Gemini TTS request failed: {e}') from None

        for cand in body.get('candidates') or []:
            parts = (cand.get('content') or {}).get('parts') or []
            for part in parts:
                inline = part.get('inlineData') or part.get('inline_data')
                if inline and inline.get('data'):
                    mime = inline.get('mimeType') or inline.get('mime_type') or 'audio/L16;codec=pcm;rate=24000'
                    return _decode_audio(inline['data'], mime)

        reason = ((body.get('candidates') or [{}])[0]).get('finishReason') or 'no audio returned'
        raise SystemExit(f'Gemini TTS returned no audio ({reason}). Check the model ({model}) and input text.')
