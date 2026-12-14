"""Piper (OHF-Voice/piper1-gpl) through piper-tts: small ONNX voices that read instantly on the CPU.

One `<voice>.onnx` model and its `<voice>.onnx.json` config per voice, in the engine's model folder; every voice found
there is offered. Has no seed: the same settings give the same reading every time. Works with piper-tts 1.2 (whose
synthesize() writes a wav file) and 1.3+ (SynthesisConfig, synthesize_wav() and a streaming synthesize()).

The host process reads this module's constants (VOICE_META) by loading it by path, so the top level imports only the
standard library, numpy and tts_takes_engine; piper itself is imported in the engine process.
"""

import importlib
import inspect
import io
import os
import wave

import numpy as np
from tts_takes_engine import Engine

#: the voices the catalog downloads (engine.toml [[models.files]]); offered until the model folder has any
DEFAULT_VOICES = ['tr_TR-dfki-medium', 'en_US-lessac-medium']

#: language and voice of the well-known rhasspy/piper-voices voices, for the page's voice menu
VOICE_META = {
    'tr_TR-dfki-medium': 'Turkish · Male',
    'tr_TR-fahrettin-medium': 'Turkish · Male',
    'tr_TR-fettah-medium': 'Turkish · Male',
    'en_US-lessac-medium': 'American English · Female',
    'en_US-lessac-high': 'American English · Female',
    'en_US-amy-medium': 'American English · Female',
    'en_US-ryan-high': 'American English · Male',
    'en_US-joe-medium': 'American English · Male',
    'en_US-hfc_female-medium': 'American English · Female',
    'en_US-hfc_male-medium': 'American English · Male',
    'en_GB-alan-medium': 'British English · Male',
    'en_GB-alba-medium': 'British English · Female',
    'en_GB-jenny_dioco-medium': 'British English · Female',
    'en_GB-northern_english_male-medium': 'British English · Male',
}


def models_root():
    """The central model store. tts-takes always gives engine processes TTS_TAKES_MODELS_DIR; without it (an adapter
    run by hand), the default `<TTS_TAKES_HOME or ~/.tts-takes>/models`."""
    d = os.environ.get('TTS_TAKES_MODELS_DIR')
    if d:
        return os.path.abspath(os.path.expanduser(d))
    return os.path.join(os.path.expanduser(os.environ.get('TTS_TAKES_HOME') or '~/.tts-takes'), 'models')


def _kwargs_for(fn, kwargs):
    """The keyword arguments `fn` accepts: all of them if it takes **kwargs or its signature cannot be read."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return dict(kwargs)
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return dict(kwargs)
    return {k: v for k, v in kwargs.items() if k in params}


def _accepts(fn, name):
    """Whether `fn` has a parameter called `name` (False if its signature cannot be read)."""
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def _piper_voice_cls():
    """(PiperVoice, SynthesisConfig or None) from whichever module piper-tts installed: `piper` (1.2 and 1.3+), or
    `piper_tts`. SynthesisConfig exists only in piper-tts 1.3+."""
    errors = []
    for name in ('piper', 'piper_tts'):
        try:
            mod = importlib.import_module(name)
            cls = mod.PiperVoice
        except (ImportError, AttributeError) as e:
            errors.append(f'{name}: {e}')
            continue
        config = getattr(mod, 'SynthesisConfig', None)
        if config is None:
            try:
                config = getattr(importlib.import_module(name + '.config'), 'SynthesisConfig', None)
            except ImportError:
                config = None
        return cls, config
    raise SystemExit(
        f"piper-tts is not installed in this engine's environment ({'; '.join(errors)}). "
        'Install it in Model Hub → Download & Install, or with `tts-takes engine update piper`.'
    )


def _num(settings, key, default):
    v = settings.get(key)
    return float(default if v is None or v == '' else v)


def _read_wav(buf):
    """Mono float32 samples and the sample rate of a wav file in memory."""
    buf.seek(0)
    with wave.open(buf, 'rb') as w:
        sr, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width == 1:  # 8-bit wav is unsigned
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 4:
        x = np.frombuffer(raw, dtype='<i4').astype(np.float32) / 2147483648.0
    else:
        x = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768.0
    if channels > 1:
        x = x[: len(x) - len(x) % channels].reshape(-1, channels).mean(axis=1)
    return np.ascontiguousarray(x, dtype=np.float32), int(sr)


class PiperEngine(Engine):
    name = 'piper'  # settings, controls, capabilities and model files: engine.toml next to this file

    def model_dir(self):
        """The folder with the voices: the config's `model_dir`, then $TTS_TAKES_PIPER_DIR, then the central model
        store's `<models_root>/piper` (where Model Hub and `tts-takes generate` download them)."""
        m = (self.spec or {}).get('models') or {}
        d = self.options.get('model_dir') or os.environ.get(m.get('dir_env') or 'TTS_TAKES_PIPER_DIR')
        return os.path.expanduser(d) if d else os.path.join(models_root(), self.name)

    def list_voices(self):
        """The voices in the model folder (the *.onnx files), or the catalog's starter voices while it has none."""
        d = self.model_dir()
        try:
            names = sorted(f[: -len('.onnx')] for f in os.listdir(d) if f.endswith('.onnx') and not f.startswith('.'))
        except OSError:
            names = []
        return names or list(DEFAULT_VOICES)

    def voices(self):
        return self.list_voices()

    def _default_voice(self):
        voice = ((self.spec or {}).get('settings') or {}).get('voice') or {}
        return voice.get('default') or DEFAULT_VOICES[0]

    def load(self):
        d = self.model_dir()
        voice = self._default_voice()
        need = [voice + '.onnx', voice + '.onnx.json']
        missing = need if not os.path.isdir(d) else [f for f in need if not os.path.exists(os.path.join(d, f))]
        if missing:  # tts-takes downloads them (after asking) before it loads the engine; see tts_takes/models.py
            raise SystemExit(
                f'Piper voice files missing in {d}: {", ".join(missing)}. Download them in Model Hub → Download & Install, '
                'or run `tts-takes generate`, which offers to download them.'
            )
        self.PiperVoice, self.SynthesisConfig = _piper_voice_cls()
        self._voices = {}  # {voice name: PiperVoice}, each loaded the first time a take asks for it

    def _voice(self, name):
        if name not in self._voices:
            d = self.model_dir()
            path = os.path.join(d, name + '.onnx')
            if not os.path.exists(path):
                raise SystemExit(
                    f'Piper voice "{name}" is not in {d} (it has: {", ".join(self.list_voices())}). '
                    'Put its .onnx and .onnx.json files from https://huggingface.co/rhasspy/piper-voices there.'
                )
            load = self.PiperVoice.load
            self._voices[name] = load(path, **_kwargs_for(load, {'config_path': path + '.json'}))
        return self._voices[name]

    def synth(self, text, settings, seed, phonemes=None):
        name = os.path.basename(str(settings.get('voice') or self._default_voice()).strip())
        voice = self._voice(name)
        speed = _num(settings, 'speed', 1.0)
        if speed <= 0:
            raise SystemExit('speed must be above 0')
        length_scale = 1.0 / speed
        noise_scale = _num(settings, 'noise_scale', 0.667)
        noise_w = _num(settings, 'noise_w', 0.8)
        silence = max(0.0, _num(settings, 'sentence_silence', 0.0))

        if self.SynthesisConfig is not None:  # piper-tts 1.3+
            cfg_cls = self.SynthesisConfig
            cfg = cfg_cls(
                **_kwargs_for(cfg_cls, {'length_scale': length_scale, 'noise_scale': noise_scale, 'noise_w_scale': noise_w})
            )
            if silence > 0:
                # synthesize_wav() puts no pause between sentences; the streaming synthesize() gives one chunk each
                joined = self._join_sentences(voice, text, cfg, silence)
                if joined is not None:
                    return joined
            if callable(getattr(voice, 'synthesize_wav', None)):
                return self._to_wav(voice, lambda w: voice.synthesize_wav(text, w, syn_config=cfg))
            return self._to_wav(voice, lambda w: voice.synthesize(text, w, syn_config=cfg))

        kwargs = {'length_scale': length_scale, 'noise_scale': noise_scale, 'noise_w': noise_w, 'sentence_silence': silence}
        return self._to_wav(voice, lambda w: voice.synthesize(text, w, **_kwargs_for(voice.synthesize, kwargs)))

    def _join_sentences(self, voice, text, cfg, silence):
        """The sentences of the streaming API (piper-tts 1.3+) joined with `silence` seconds between them, or None if
        this voice has no streaming synthesize() giving float audio chunks."""
        stream = getattr(voice, 'synthesize', None)
        if not callable(stream) or _accepts(stream, 'wav_file'):
            return None
        parts, sr = [], None
        for chunk in stream(text, syn_config=cfg):
            audio = getattr(chunk, 'audio_float_array', None)
            rate = getattr(chunk, 'sample_rate', None)
            if audio is None or not rate:
                return None
            if sr is not None and rate != sr:
                return None
            sr = int(rate)
            a = np.asarray(audio, dtype=np.float32).reshape(-1)
            if a.size:
                if parts:
                    parts.append(np.zeros(int(round(silence * sr)), np.float32))
                parts.append(a)
        if not parts:
            raise SystemExit('Piper produced no audio for this line.')
        return np.concatenate(parts), sr

    def _to_wav(self, voice, write):
        """Let piper write a wav file in memory, then read it back as float32 mono."""
        buf = io.BytesIO()
        with wave.open(buf, 'wb') as w:
            # piper-tts 1.2 and 1.3 set the format themselves; this is for any version that does not
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(getattr(getattr(voice, 'config', None), 'sample_rate', 0) or 22050))
            write(w)
        x, sr = _read_wav(buf)
        if not x.size:
            raise SystemExit('Piper produced no audio for this line.')
        return x, sr
