# Contributing

Thank you for helping. A few things keep this project easy to trust and easy to use.

## Setting up

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ./engine -e '.[test]'
.venv/bin/python -m pytest -q
uvx ruff check src engine tests scripts && uvx ruff format --check src engine tests scripts
```

Working on the Studio UI with Vite (`cd web && npm run dev`, port 5173): start the backend with
`tts-takes listen --no-browser`, then open its printed link with `5173` in place of `8765`. Vite passes `/api` on,
so the link signs the dev page in too.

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
`tts-takes engine add path/to/your-engine/`, and put it in `catalog/` to ship it. The engine's process has no internet:
list plain model files under `[[models.files]]` (tts-takes downloads them first) and get a Hugging Face model with
`tts_takes_engine.fetch(repo)`, for a repo the description pins to a commit. A catalog engine also gets a lock
file (`[runtime] lock`): run `python scripts/update_locks.py` with the uv that `docker/requirements.in` pins, and add
any advisory you cannot fix, with the reason, to `scripts/accepted-advisories.toml`.

## Style

ruff decides (`ruff format`, single quotes, 130 columns). Plain words in messages to the user: say what happened and
what to do next.
