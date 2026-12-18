"""tts-takes-engine: what runs inside a speech engine's own Python environment.

An engine's environment needs only this package (the adapter base class and the protocol), its own speech package and
numpy and soundfile, not tts-takes itself: this package never imports `tts_takes`.

The engine runs as one long-lived process (`python -m tts_takes_engine serve ...`, started by tts-takes when it is first
needed), so its model is loaded once and stays loaded while it is used. tts-takes talks to it in JSON lines; see
host.py for the protocol.
"""

import importlib
import os
import sys

#: version of the JSON-lines protocol between tts-takes and an engine process
PROTOCOL = 1


class Engine:
    """The adapter base class. A subclass implements load() and synth(), and phonemize() and list_voices() if it can.

    `self.options` is the [engines.<name>] table of the project's config (model paths, device, ...); `self.spec` is the
    engine's description (its engine.toml as a dict: `models`, `capabilities`, ...), so an adapter does not hard-code
    its model files."""

    name = 'base'
    # The attributes below are read only for engines without a description (named as "package.module:Class").
    # Engines with an engine.toml declare all of this there instead.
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
        self.spec = {}

    def load(self):
        """Load the model. Called once, before the first synth() or phonemize()."""

    def synth(self, text, settings, seed, phonemes=None):
        """Return (samples, sample_rate) or, if the engine gives timings, (samples, sample_rate, timings) where timings
        is a list of (phoneme_char, start_s, end_s) covering the phoneme string, spaces included."""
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


# Set by the engine process while it answers a request, so questions, progress and downloads reach whoever asked.
_asker = None
_logger = None
_fetcher = None


def ask(question):
    """Ask before a download. In an engine process the question goes to the program that asked for the work (which
    asks you in the terminal, or answers no on the page unless TTS_TAKES_YES=1). Elsewhere it asks on the terminal."""
    if _asker is not None:
        return bool(_asker(question))
    if os.environ.get('TTS_TAKES_YES') == '1':
        return True
    if not sys.stdin or not sys.stdin.isatty():
        print(question + '\nNot a terminal, so not downloading. Run again in a terminal, or with --yes.', file=sys.stderr)
        return False
    return input(question + ' [y/N] ').strip().lower() in ('y', 'yes')


def log(message):
    """A progress line for whoever asked for the work (for example "downloading kokoro-v1.0.onnx")."""
    if _logger is not None:
        _logger(message)
    else:
        print(message, flush=True)


def fetch(repo):
    """The folder with Hugging Face model `repo`, downloaded first if it is not there yet. In an engine process (which
    has no internet) tts-takes downloads it: after asking, only a model the engine's description pins (its `hf_repo`
    or one in [models.revisions]), every file checked. Raises SystemExit if it is not downloaded. Elsewhere (an
    adapter run by hand) returns None: the adapter downloads it itself."""
    if _fetcher is not None:
        return _fetcher(repo)
    return None
