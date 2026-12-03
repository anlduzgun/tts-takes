"""Speech engines.

An engine turns text into a mono float32 waveform. It has two parts:

- a description, `catalog/<name>.toml` (or `~/.tts-takes/engines/<name>/engine.toml`), with its settings, controls,
  capabilities and model files. The main process reads only this (see specs.py), so it never imports engine code;
- an adapter: a subclass of `tts_takes_engine.Engine`, imported only in the engine's own process, which runs in the
  engine's own Python environment (see tts_takes_engine/host.py and engine_client.py).

An engine can also be named in a config as "package.module:ClassName" without a description; then the class itself
must carry `settings`, `controls` and the capability flags of `Engine`, and is imported to read them.

`Engine`, `ask` and `load_class` are importable from here too, for engines written for earlier versions.
"""

from tts_takes_engine import Engine, ask, load_class, log  # noqa: F401
