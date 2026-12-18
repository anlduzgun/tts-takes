# tts-takes-engine

The part of [tts-takes](../README.md) that runs inside a speech engine's own Python environment: the `Engine` base
class an adapter subclasses, and the long-lived engine process tts-takes talks to in JSON lines (see
[`src/tts_takes_engine/host.py`](src/tts_takes_engine/host.py) for the protocol). It does not import tts-takes, so an
engine's environment needs only this, numpy, soundfile and the engine's own packages.

The engine process has no internet (tts-takes starts it in a box; see `src/tts_takes/offline.py` in tts-takes). An
adapter that needs a Hugging Face model calls `tts_takes_engine.fetch(repo)`: tts-takes asks the user, downloads the
model if the engine's description pins it to a commit, checks it, and returns its folder.

`tts-takes engine add NAME` installs it into the engine's environment for you.
