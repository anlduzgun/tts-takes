"""Speech engines.

An engine turns text into a mono float32 waveform. It has two parts:

- a description, `catalog/<name>.toml` (or `~/.tts-takes/engines/<name>/engine.toml`), with its settings, controls,
  capabilities and model files. The main process reads only this (see specs.py), so it never imports engine code;
- an adapter: a class with the interface below, imported only in the engine's own Python environment (by worker.py).

An engine can also be named in a config as "package.module:ClassName" without a description; then the class itself
must carry `settings`, `controls` and the capability flags below, and is imported to read them.
"""

import importlib


class Engine:
    name = 'base'
    # The attributes below are read only for engines without a description (named as "package.module:Class").
    # Engines with a catalog/<name>.toml declare all of this there instead.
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

    def list_voices(self):
        """Built-in voice names, if the engine can list them without loading the model (for the page's voice menu)."""
        return []


def load_class(path):
    """Import "package.module:Class"."""
    mod, _, cls = path.partition(':')
    if not cls:
        raise SystemExit(f'engine adapter "{path}": expected "package.module:Class"')
    return getattr(importlib.import_module(mod), cls)


def engine_class(name):
    """The adapter class of an engine, for the engine's own process (worker.py). The main process uses
    specs.find(name) instead, which does not import the engine's code."""
    from ..specs import find

    return load_class(find(name).adapter)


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
