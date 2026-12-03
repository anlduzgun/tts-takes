# Contributing

Thank you for helping. A few things keep this project easy to trust and easy to use.

## Setting up

```bash
uv venv --python 3.11 .venv-kokoro
uv pip install --python .venv-kokoro/bin/python -e ".[kokoro]" pytest ruff
.venv-kokoro/bin/python -m pytest -q
uvx ruff check src tests && uvx ruff format --check src tests
```

The tests need no speech model. If you change generation, also run `tts-takes init` in an empty folder and
`tts-takes generate` with the engine you touched.

## Rules for voices and models

- **No voice recordings of real people** in this repository: not as examples, test data or reference clips.
- Never add a way to remove or skip Chatterbox's watermark, and keep it on after any processing (see `deepen`).
- Nothing is downloaded without asking first. A new download names what it is, where it comes from, how big it is and
  under which licence, and is checked against a checksum where one is known.
- A new engine or model comes with its licence (and its dependencies' licences, if unusual) in the README table.

## Adding an engine

Write a class like `src/tts_takes/engines/kokoro.py`: `settings` with defaults, `controls` that describe them (they become
the page's sliders and what Claude reads), `load()` and `synth()`. Register it in `ENGINES` and add its extra to
`pyproject.toml`. If it can report when each sound is spoken, set `timed = True` to get emphasis for free.

## Style

ruff decides (`ruff format`, single quotes, 130 columns). Plain words in messages to the user: say what happened and
what to do next.
