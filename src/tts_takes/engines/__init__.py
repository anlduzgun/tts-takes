"""Speech engines.

An engine turns text into a mono float32 waveform. To add one, write a class with the interface below (see kokoro.py
for an example) and either register it in ENGINES or name it in the config as "package.module:ClassName".
"""

import importlib

ENGINES = {
    'kokoro': 'tts_takes.engines.kokoro:KokoroEngine',
    'chatterbox': 'tts_takes.engines.chatterbox:ChatterboxEngine',
}


class Engine:
    name = 'base'
    #: settings a take may set for this engine, with defaults; anything else in a take is rejected
    settings = {}
    #: how each setting can be changed on the page and by Claude: {setting: {kind, min, max, step, help}}
    #: kind is 'range', 'voice', 'ref', 'choice' (with 'options') or 'text'
    controls = {}
    #: True if the same text and settings always give practically the same reading (same timing and intonation), so a
    #: re-roll with a new seed would give nothing new; other settings are needed instead
    deterministic = False
    #: True if synth() also returns where each phoneme is, which lets tts-takes emphasise a marked word afterwards
    timed = False
    #: True if the engine can read phonemes (IPA) instead of text
    phonemes = False

    def __init__(self, options):
        """options: the [engines.<name>] table from the config (model paths, device, ...)."""
        self.options = options

    def load(self):
        """Load the model. Called once before a batch of jobs."""

    def synth(self, text, settings, seed, phonemes=None):
        """Return (samples, sample_rate) or, if `timed`, (samples, sample_rate, timings) where timings is a list of
        (phoneme_char, start_s, end_s) covering the phoneme string, spaces included."""
        raise NotImplementedError

    def phonemize(self, text, settings):
        raise NotImplementedError


def engine_class(name):
    path = ENGINES.get(name, name)
    if ':' not in path:
        raise SystemExit(f'unknown engine "{name}"; known: {", ".join(ENGINES)} (or give "package.module:Class")')
    mod, cls = path.split(':', 1)
    return getattr(importlib.import_module(mod), cls)


def ask(question):
    """Ask before a download. TTS_TAKES_YES=1 answers yes without asking (for scripts)."""
    import os
    import sys

    if os.environ.get('TTS_TAKES_YES') == '1':
        return True
    if not sys.stdin or not sys.stdin.isatty():
        print(question + '\nNot a terminal, so not downloading. Run again in a terminal, or with --yes.', file=sys.stderr)
        return False
    return input(question + ' [y/N] ').strip().lower() in ('y', 'yes')
