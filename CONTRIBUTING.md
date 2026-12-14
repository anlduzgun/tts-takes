# Contributing

Thank you for helping. A few things keep this project easy to trust and easy to use.

## Setting up

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ./engine -e '.[test]'
.venv/bin/python -m pytest -q
uvx ruff check src engine tests && uvx ruff format --check src engine tests
```

This development environment has no speech engine and needs none: the tests use a small fake engine. Engines live in
their own environments (`tts-takes engine add kokoro`), never in this folder. If you change generation, also run
`tts-takes init` in an empty folder and `tts-takes generate` with the engine you touched.

## Rules for voices and models

- **No voice recordings of real people** in this repository: not as examples, test data or reference clips.
- Never add a way to remove or skip Chatterbox's watermark, and keep it on after any processing (see `deepen`).
- Nothing is downloaded without asking first. A new download names what it is, where it comes from, how big it is and
  under which licence, and is checked against a checksum where one is known.
- A new engine or model comes with its licence (and its dependencies' licences, if unusual) in the README table.

## Adding an engine

An engine is a folder with `engine.toml` and `adapter.py`, like `src/tts_takes/catalog/kokoro/`: the description lists
the settings with defaults and the controls that describe them (they become the page's sliders and what Claude reads),
the packages and the model files with their sizes, licence and SHA-256; the adapter implements `load()` and `synth()`.
If it can report when each sound is spoken, set `timings = true` to get emphasis for free. Try it with
`tts-takes engine add path/to/your-engine/`, and put it in `catalog/` to ship it.

## Style

ruff decides (`ruff format`, single quotes, 130 columns). Plain words in messages to the user: say what happened and
what to do next.
