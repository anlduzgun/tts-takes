# tts-takes

Make several takes of every line of a narration with local text-to-speech, listen to them side by side in your browser,
pick the best one per line, and export the picks with a manifest that a video editor, a game or a web page can read.

Speech models are uneven: the same line comes out natural in one take and rushed or oddly stressed in the next. The
reliable fix is the one a voice director uses: record a few takes and choose by ear. This tool does the tedious parts:

- **generate** every line with every take you define: different engines (Kokoro, Chatterbox; others can be added),
  voices or reference clips, `speed`, `exaggeration`, `cfg`, seeds;
- **listen** on a local page: the takes of a line next to each other, with waveform, length, loudness, keyboard
  shortcuts, level-matched playback (so the louder take does not win just for being louder), notes, and an
  *Again* button that makes one more take of a line with a new seed;
- **export** the chosen takes as `<id>.wav` plus `manifest.json` with each file's duration and the gain that brings
  it to a common loudness.

Everything runs on your own machine. Nothing is uploaded.

![The listening page: one row per line, takes side by side](docs/screenshot.jpg)

## Install

Needs Python 3.10–3.13 and [uv](https://docs.astral.sh/uv/) (or plain `python -m venv` and `pip`).

Kokoro and Chatterbox need different versions of numpy, so each gets its own environment. Install one or both:

```bash
git clone https://github.com/<you>/tts-takes && cd tts-takes

# Kokoro: small and fast (about 200 MB of Python packages, then 353 MB of model files on first use)
uv venv --python 3.11 .venv-kokoro
uv pip install --python .venv-kokoro/bin/python -e ".[kokoro]"

# Chatterbox: more natural, slower, larger (about 1 GB of Python packages incl. PyTorch, then 3 GB of weights on first use)
uv venv --python 3.11 .venv-chatterbox
uv pip install --python .venv-chatterbox/bin/python -e ".[chatterbox]"
```

Run the `tts-takes` command from either environment, e.g. `alias tts-takes="$PWD/.venv-kokoro/bin/tts-takes"`. When a
take needs the other engine, tts-takes finds `.venv-<engine>` in this folder and runs that engine there. (Or set
`python = "..."` under `[engines.<name>]` in the config.)

**Model files are downloaded only after you say yes.** On first use each engine names what it needs, where from, how
big and under which licence, and asks. `--yes` skips the question for scripts. Kokoro's files are checked against
known SHA-256 sums.

## Quick start

```bash
mkdir my-narration && cd my-narration
tts-takes init            # writes tts-takes.toml and script.txt (a six-line example)
tts-takes generate        # every line × every take; run it again later and it only makes what is missing
tts-takes listen          # opens http://localhost:8765
```

The example asks for two Kokoro and three Chatterbox takes of each line. If you installed only one engine, delete the
`[[takes]]` of the other from `tts-takes.toml` first. On an Apple M-series Mac, Kokoro needs about a second per line and
Chatterbox about seven.

On the page: `↓`/`↑` move between lines, `1`…`9` play a take, `Enter` picks the selected take and moves on, `a` plays
all takes of a line in turn, `n` adds a note, `r` makes one more take, `?` shows all keys. Then:

```bash
tts-takes export          # → takes/export/open.wav, 02.wav, … and manifest.json  (or press "Export picks")
```

Picks and notes are saved as you go (`takes/picks.json`, `takes/notes.json`), so you can stop and come back.

## The script

Plain text, one line of narration per line of the file:

```text
# comments start with #
[open]  Look up on a clear night.
        Every star you see is a [[sun]].
        Some are so far away that their light left them before you were [[born]].   | max 4.5
```

- `[id]` names a line; unnamed lines are numbered `01`, `02`, …. The id becomes the exported file name.
- `[[word]]` marks the word to lean on. It is underlined on the page and removed before speaking. (No engine here
  can be told where to put stress; a short sentence with the key word last is what works.)
- `| max 4.5` is the longest the line may run, in seconds, e.g. the gap before the next cut. Longer takes are flagged.

If you change a line's text, the next `generate` makes it again; old takes of it are marked *old text* on the page.

## The config

`tts-takes.toml`, made by `tts-takes init`, explained line by line in its comments. The heart of it is one `[[takes]]`
entry per take:

```toml
[[takes]]
name = "kokoro-adam"
engine = "kokoro"
voice = "am_adam"          # tts-takes voices
speed = 0.92

[[takes]]
name = "cb-onyx"
engine = "chatterbox"
ref = "kokoro:am_onyx@0.85"  # a reference voice made locally from a synthetic Kokoro voice
exaggeration = 0.4         # liveliness, 0.25–2
cfg = 0.25                 # lower = slower, more deliberate
deepen = 0.95              # 5% slower and lower
seeds = [7, 107]           # one take per seed
```

| Engine | Settings | Notes |
|---|---|---|
| `kokoro` | `voice`, `speed`, `lang` | 82 M parameters, fast even on a CPU, 54 voices in nine languages (the first letter of a voice is its language: `a` American, `b` British English, …). No seed: the same settings give the same reading every time, so there is no *Again*; vary `voice` or `speed` instead. |
| `chatterbox` | `ref`, `exaggeration`, `cfg`, `temperature`, `deepen`, seeds | 500 M parameters, English. More natural rhythm. Speaks in its built-in voice or in the voice of `ref`, a ~10 s clip. Uses CUDA or Apple `mps` when available. |

Other settings: `title`, `script`, `out` (folder for everything generated), `target_lufs` (default −18), and
`[pronounce]`, plain replacements applied before speaking (`"300,000" = "three hundred thousand"`). Write numbers
out like that: engines guess at figures.

Tips that came from using this on real narration:

- Short sentences, one thought each, the important word last. A rewrite fixes more than any setting.
- Generate two or three lines in several voices first and choose a voice by ear before generating everything.
- Run one large model at a time: two Chatterbox processes can fill 16 GB of memory.
- Don't speed a take up to fit a slot; pick a shorter take or shorten the line.

## The manifest

```json
{
 "generator": "tts-takes 0.1.0",
 "target_lufs": -18.0,
 "gain_applied": false,
 "lines": {
  "open": { "file": "open.wav", "dur": 1.84, "gain": 1.21, "lufs": -19.7, "peak_db": -4.1,
            "text": "Look up on a clear night.", "take": "cb-onyx-s107", "engine": "chatterbox", "seed": 1278,
            "settings": { "ref": "kokoro:am_onyx@0.85", "exaggeration": 0.4, "cfg": 0.25, "temperature": 0.8, "deepen": 0.95 } }
 }
}
```

`dur` is in seconds. `gain` is the linear factor that brings the line to `target_lufs` (integrated loudness, ITU-R
BS.1770) without its peak going above −1 dBFS; multiply by it when you play the file. With `--apply-gain` the files are
written already levelled and `gain` is 1. `text` is the line as written in the script, `[[marks]]` included. A take's `note` is included when you wrote one.

## Adding an engine

An engine is a small class: `load()` once, then `synth(text, settings, seed)` returns a mono float32 array and a sample
rate. See [`src/tts_takes/engines/kokoro.py`](src/tts_takes/engines/kokoro.py) (about 60 lines). Register it in
`ENGINES` in [`engines/__init__.py`](src/tts_takes/engines/__init__.py), or name it in a take as
`engine = "mypackage.module:MyEngine"`. Each engine runs in its own process, so it may live in its own environment.

## Voices, consent and the watermark

- **Only use a voice you have the right to use.** Cloning a real person's voice with `ref` needs that person's consent.
  Do not use it to imitate anyone, living or dead, who has not agreed. The `kokoro:VOICE@SPEED` reference makes a
  reference clip from a synthetic Kokoro voice, so no real person's voice is copied.
- This repository ships **no voice recordings** of anyone. Reference clips it makes are generated on your machine.
- **Chatterbox marks everything it makes** with Resemble AI's inaudible Perth watermark, which identifies the audio as
  AI-generated. tts-takes keeps it on and has no option to remove it: after `deepen` changes the audio, the watermark is
  applied again. `tts-takes watermark FILE…` (in the Chatterbox environment) checks files for it.
- Say that the narration is synthetic where your audience would want to know (YouTube, for example, asks creators to
  disclose realistic synthetic media).

## Licences

tts-takes itself is MIT-licensed (see [LICENSE](LICENSE)). It does not include any model, voice or engine; it
downloads or calls them only when you install and use them, and each comes with its own licence:

| Component | What it is | Licence | Source |
|---|---|---|---|
| Chatterbox (`chatterbox-tts`) | speech model code | MIT. Retired research code since August 2026, no longer maintained (per its README). | [resemble-ai/chatterbox](https://github.com/resemble-ai/chatterbox) |
| Chatterbox weights, incl. the built-in voice (`conds.pt`) | model files, ~3 GB | MIT (model card). The model card does not say whose recording the built-in voice was made from; it says its prompts are "sourced from freely available data on the internet". | [ResembleAI/chatterbox](https://huggingface.co/ResembleAI/chatterbox) |
| Perth (`resemble-perth`) | the watermarker | MIT | [resemble-ai/Perth](https://github.com/resemble-ai/Perth) |
| Kokoro-82M | speech model and its voices | Apache 2.0. Trained, per its model card, on permissive or non-copyrighted audio (public domain, Apache/MIT, and some CC BY 3.0/4.0 sets). | [hexgrad/Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) |
| `kokoro-v1.0.onnx`, `voices-v1.0.bin` | Kokoro converted to ONNX, 325 MB + 28 MB | Apache 2.0 (the model's licence; the kokoro-onnx project states "kokoro model: Apache 2.0") | [kokoro-onnx release model-files-v1.0](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0) |
| `kokoro-onnx` | runtime for the above | MIT | [thewh1teagle/kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) |

Worth knowing before you ship a product built on these environments (not this tool):

- Kokoro reads text through **eSpeak NG** (bundled as a shared library in the `espeakng-loader` wheel) and
  **phonemizer**; both are **GPL-3.0-or-later**.
- Chatterbox's dependencies include **pykakasi** (GPL-3.0-or-later) and **soxr** (LGPL-2.1-or-later); the rest of its
  large dependency tree (PyTorch, transformers, …) is under permissive licences.
- The audio you generate is yours to use under the model licences above; the watermark stays in Chatterbox's output.

Licences were checked in December 2026. Check again if you depend on them.

## Status

A small tool, used on real narration, tested on macOS (Apple Silicon). Linux should work; Windows is untested.
Issues and engine adapters are welcome.
