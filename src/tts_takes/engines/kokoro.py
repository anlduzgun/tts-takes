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
SHA256 = {'kokoro-v1.0.onnx': 'beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a',
          'voices-v1.0.bin': 'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d'}
# the first letter of a voice name is its language
LANG = {'a': 'en-us', 'b': 'en-gb', 'e': 'es', 'f': 'fr-fr', 'h': 'hi', 'i': 'it', 'j': 'ja', 'p': 'pt-br', 'z': 'cmn'}
DEFAULT_DIR = os.path.join(os.path.expanduser('~'), '.cache', 'tts-takes', 'kokoro')


class KokoroEngine(Engine):
    name = 'kokoro'
    settings = {'voice': 'af_heart', 'speed': 1.0, 'lang': None}
    deterministic = True

    def model_dir(self):
        return os.path.expanduser(self.options.get('model_dir') or os.environ.get('TTS_TAKES_KOKORO_DIR') or DEFAULT_DIR)

    def load(self):
        from kokoro_onnx import Kokoro
        d = self.model_dir()
        missing = [f for f in FILES if not os.path.exists(os.path.join(d, f))]
        if missing:
            q = ('Kokoro needs its model files, which are not in %s yet:\n' % d +
                 ''.join('  %s (%s) from %s%s\n' % (f, FILES[f], RELEASE, f) for f in missing) +
                 'Licence: Apache 2.0 (Kokoro-82M by hexgrad, converted to ONNX by the kokoro-onnx project). Download?')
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

    def synth(self, text, settings, seed):
        voice = settings['voice']
        lang = settings.get('lang') or LANG.get(voice[0], 'en-us')
        x, sr = self.k.create(text, voice=voice, speed=float(settings['speed']), lang=lang)
        return x, sr
