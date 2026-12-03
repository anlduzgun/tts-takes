# tts-takes-engine

The part of [tts-takes](../README.md) that runs inside a speech engine's own Python environment: the `Engine` base
class an adapter subclasses, and the long-lived engine process tts-takes talks to in JSON lines (see
[`src/tts_takes_engine/host.py`](src/tts_takes_engine/host.py) for the protocol). It does not import tts-takes, so an
engine's environment needs only this, numpy, soundfile and the engine's own packages.

`tts-takes engine add NAME` installs it into the engine's environment for you.
