"""Kokoro (hexgrad/Kokoro-82M, Apache 2.0) through kokoro-onnx (MIT).

Fast, 54 built-in voices, has a speed setting. Has no seed: the same settings give the same reading every time (same
timing and intonation; only inaudible sample-level noise differs between runs).
"""

import os

from tts_takes_engine import Engine

# the first letter of a voice name is its language
LANG = {'a': 'en-us', 'b': 'en-gb', 'e': 'es', 'f': 'fr-fr', 'h': 'hi', 'i': 'it', 'j': 'ja', 'p': 'pt-br', 'z': 'cmn'}
MODEL_FILES = ['kokoro-v1.0.onnx', 'voices-v1.0.bin']


def models_root():
    """The central model store. tts-takes always gives engine processes TTS_TAKES_MODELS_DIR; without it (an adapter
    run by hand), the default `<TTS_TAKES_HOME or ~/.tts-takes>/models`."""
    d = os.environ.get('TTS_TAKES_MODELS_DIR')
    if d:
        return os.path.abspath(os.path.expanduser(d))
    return os.path.join(os.path.expanduser(os.environ.get('TTS_TAKES_HOME') or '~/.tts-takes'), 'models')


def _legacy_dir(d):
    """A `~/.cache/...` default folder (where versions before the central store downloaded to), following
    XDG_CACHE_HOME the way tts-takes does."""
    if d.startswith('~/.cache/') and os.environ.get('XDG_CACHE_HOME'):
        d = os.path.join(os.environ['XDG_CACHE_HOME'], d[len('~/.cache/') :])
    return os.path.expanduser(d)


class KokoroEngine(Engine):
    name = 'kokoro'  # settings, controls, capabilities and model files: engine.toml next to this file

    def model_dir(self):
        """The folder with the model files, found the way tts-takes finds it (specs.EngineSpec.model_dir): the
        config's `model_dir`, then $TTS_TAKES_KOKORO_DIR; else the central store (`<models_root>/kokoro`) if it has
        the files, then the legacy default folder (~/.cache/tts-takes/kokoro) if it has them, else the central store."""
        m = self.spec.get('models', {})
        default = m.get('default_dir', '')
        d = self.options.get('model_dir') or os.environ.get(m.get('dir_env') or 'TTS_TAKES_KOKORO_DIR')
        if not d and default and not default.startswith(('~/.cache/', '~/.tts-takes/models/')):
            d = default  # a description that keeps its files in a folder of its own
        if d:
            return os.path.expanduser(d)
        files = [f['file'] if isinstance(f, dict) else f for f in m.get('files', [])] or MODEL_FILES
        central = os.path.join(models_root(), self.name)
        for folder in (central, _legacy_dir(default) if default else None):
            if folder and all(os.path.exists(os.path.join(folder, f)) for f in files):
                return folder
        return central

    def list_voices(self):
        """The voice names, read from the voices file without loading the model (works in any environment)."""
        import numpy as np

        f = os.path.join(self.model_dir(), 'voices-v1.0.bin')
        return sorted(np.load(f).files) if os.path.exists(f) else []

    def load(self):
        from kokoro_onnx import Kokoro

        d = self.model_dir()
        missing = [f['file'] for f in self.spec['models']['files'] if not os.path.exists(os.path.join(d, f['file']))]
        if missing:  # tts-takes downloads them (after asking) before it loads the engine; see tts_takes/models.py
            raise SystemExit(
                f'Kokoro model files missing in {d}: {", ".join(missing)}. `tts-takes generate` offers to download them.'
            )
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
