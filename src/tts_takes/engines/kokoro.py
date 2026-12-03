"""Kokoro (hexgrad/Kokoro-82M, Apache 2.0) through kokoro-onnx (MIT).

Fast, 54 built-in voices, has a speed setting. Has no seed: the same settings give the same reading every time (same
timing and intonation; only inaudible sample-level noise differs between runs).
"""

import hashlib
import os
import urllib.request

from . import Engine, ask

RELEASE = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/'
FILES = {'kokoro-v1.0.onnx': '325 MB', 'voices-v1.0.bin': '28 MB'}
SHA256 = {
    'kokoro-v1.0.onnx': 'beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a',
    'voices-v1.0.bin': 'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d',
}
# the first letter of a voice name is its language
LANG = {'a': 'en-us', 'b': 'en-gb', 'e': 'es', 'f': 'fr-fr', 'h': 'hi', 'i': 'it', 'j': 'ja', 'p': 'pt-br', 'z': 'cmn'}
DEFAULT_DIR = os.path.join(os.path.expanduser('~'), '.cache', 'tts-takes', 'kokoro')


class KokoroEngine(Engine):
    name = 'kokoro'
    settings = {'voice': 'af_heart', 'speed': 1.0, 'lang': None, 'sentence_pause': 0.25, 'clause_pause': 0.1}
    controls = {
        'voice': {'kind': 'voice', 'help': 'A built-in voice, or a blend such as "am_onyx:0.7+am_adam:0.3".'},
        'speed': {'kind': 'range', 'min': 0.5, 'max': 1.6, 'step': 0.01, 'help': 'Reading speed; 1 is normal.'},
        'sentence_pause': {
            'kind': 'range',
            'min': 0,
            'max': 1.5,
            'step': 0.05,
            'help': 'Seconds of silence after a full stop inside the line.',
        },
        'clause_pause': {
            'kind': 'range',
            'min': 0,
            'max': 0.8,
            'step': 0.05,
            'help': 'Seconds of silence after a comma, colon or dash.',
        },
        'lang': {
            'kind': 'choice',
            'options': [None, 'en-us', 'en-gb', 'es', 'fr-fr', 'hi', 'it', 'ja', 'pt-br', 'cmn'],
            'help': 'Pronunciation rules; empty = from the voice name.',
        },
    }
    deterministic = True
    timed = True
    phonemes = True

    def model_dir(self):
        return os.path.expanduser(self.options.get('model_dir') or os.environ.get('TTS_TAKES_KOKORO_DIR') or DEFAULT_DIR)

    def list_voices(self):
        """The voice names, read from the voices file without loading the model (works in any environment)."""
        import numpy as np

        f = os.path.join(self.model_dir(), 'voices-v1.0.bin')
        return sorted(np.load(f).files) if os.path.exists(f) else []

    def load(self):
        from kokoro_onnx import Kokoro

        d = self.model_dir()
        missing = [f for f in FILES if not os.path.exists(os.path.join(d, f))]
        if missing:
            q = (
                'Kokoro needs its model files, which are not in %s yet:\n' % d
                + ''.join('  %s (%s) from %s%s\n' % (f, FILES[f], RELEASE, f) for f in missing)
                + 'Licence: Apache 2.0 (Kokoro-82M by hexgrad, converted to ONNX by the kokoro-onnx project). Download?'
            )
            if not ask(q):
                raise SystemExit('Kokoro model files missing; nothing downloaded.')
            os.makedirs(d, exist_ok=True)
            for f in missing:
                print('downloading', f, flush=True)
                tmp = os.path.join(d, f + '.part')
                urllib.request.urlretrieve(RELEASE + f, tmp)
                h = hashlib.sha256()
                with open(tmp, 'rb') as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b''):
                        h.update(chunk)
                if h.hexdigest() != SHA256[f]:
                    os.remove(tmp)
                    raise SystemExit(f'{f}: checksum does not match the known file; deleted it.')
                os.replace(tmp, os.path.join(d, f))
        self.k = Kokoro(os.path.join(d, 'kokoro-v1.0.onnx'), os.path.join(d, 'voices-v1.0.bin'))

    def voices(self):
        return sorted(self.k.get_voices())

    def _voice(self, spec):
        """A voice name, or a weighted blend "a:0.6+b:0.4" (weights are normalised)."""
        parts = [p.strip() for p in spec.split('+') if p.strip()]
        if len(parts) == 1 and ':' not in parts[0]:
            return parts[0], parts[0]
        names, weights = [], []
        for p in parts:
            n, _, w = p.partition(':')
            names.append(n.strip())
            weights.append(float(w) if w else 1.0)
        total = sum(weights)
        style = sum(self.k.get_voice_style(n) * (w / total) for n, w in zip(names, weights, strict=True))
        return style, names[0]

    def _lang(self, settings, first):
        return settings.get('lang') or LANG.get(first[0], 'en-us')

    def phonemize(self, text, settings):
        first = settings['voice'].split('+')[0].split(':')[0].strip()
        return self.k.tokenizer.phonemize(text, self._lang(settings, first))

    def synth(self, text, settings, seed, phonemes=None):
        voice, first = self._voice(settings['voice'])
        x, sr, timings = self.k.create_timed(
            phonemes or text,
            voice=voice,
            speed=float(settings['speed']),
            lang=self._lang(settings, first),
            is_phonemes=bool(phonemes),
            sentence_pause=float(settings['sentence_pause']),
            clause_pause=float(settings['clause_pause']),
        )
        return x, sr, [(t.phoneme, t.start, t.end) for t in timings]
