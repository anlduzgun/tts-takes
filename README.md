# tts-takes

**An open-source, local-first audio notebook for you and your AI agent.**

Compare local open-source and opt-in cloud TTS models side by side in Jupyter-style cells, leave timed listening notes on exact timestamps, let AI agents propose forks and critiques over MCP, pick the best take by ear, and export a leveled `manifest.json` ready for your video editor, game, or pipeline.

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![Python 3.10–3.13](https://img.shields.io/badge/Python-3.10%E2%80%933.13-3776AB.svg)](pyproject.toml)
[![Platforms: macOS & Linux](https://img.shields.io/badge/Platforms-macOS%20%26%20Linux-059669.svg)](#status--contributing)
[![Windows: In Development](https://img.shields.io/badge/Windows-In%20Development-d97706.svg)](#status--contributing)
[![Interactive Demo](https://img.shields.io/badge/Site-Interactive%20Tour-6366f1.svg)](https://anlduzgun.github.io/tts-takes/)

> [!IMPORTANT]
> **Windows support is still in development.**  
> **macOS** and **Linux** are the tested, supported platforms (including network-isolated engine sandboxes). Native Windows does not have engine network sandboxing yet and is not fully tested — on Windows, use **[Run with Docker](#run-with-docker-linux-container)** or WSL2 for now.

<p align="center">
  <a href="https://anlduzgun.github.io/tts-takes/">
    <img src="docs/studio-preview.png" alt="tts-takes interactive audio notebook showing Chatterbox and an agent-proposed take with a timed listening note" width="100%">
  </a>
</p>

<p align="center">
  <a href="https://anlduzgun.github.io/tts-takes/"><strong>Explore the interactive tour &amp; audio demos →</strong></a>
</p>

---

## Why tts-takes?

Speech models are uneven: the same sentence sounds natural in one take and rushed or oddly stressed in the next. The reliable fix is the one a voice director uses—record multiple takes, listen side by side, tweak what is off, and pick by ear.

- **Jupyter-style Audio Notebooks (`notebooks/*.lab.json`):** Mix `Markdown` briefs, multi-model `Synthesis` cells (`⇧↵`), and shuffled `Blind A/B Arena` cells. Fork any take, inspect its lineage tree and setting diffs, then **Promote to Script** in one click.
- **Instrument-grade listening:** High-DPI `<canvas>` waveforms on a shared time axis, ITU-R BS.1770 level-matched playback (`-18 LUFS` default, toggle with `L`), 8 ms gapless A/B switching (`Shift`-click Play, then `B`), and local pitch-preserving playback speed (`0.75×` to `1.5×`).
- **Timed listening notes (`N`):** Drag across any waveform to loop a phrase and annotate exact timestamps (`start_s–end_s`). Notes travel with the take when promoted to Production Script and are readable by connected AI agents.
- **Zero built-in weights · 1-click Model Hub:** Ships with zero bundled weights or engines. Install any local engine into its own isolated `uv` environment and one central `~/.tts-takes/models/` folder after explicit size, license, and destination confirmation. Cancel cleanly any time.
- **Human + AI Agent collaboration (Global MCP):** Connect **Claude Code**, **Codex CLI**, **Antigravity**, **Cursor**, or **Gemini CLI** once with `tts-takes mcp`. Agents read your timed notes, cut padded WAV clips (`slice_audio`), propose candidate forks and structured critiques (**Try fix** / **Dismiss**), and live-sync straight into your open browser tab. **The agent proposes; you decide.**
- **Plain files you own:** Every project is readable `.wav`, `.json`, `script.txt`, `lines/*.md`, `notebooks/*.lab.json`, `log.jsonl`, optional Obsidian `vault_note` summaries, and an export `manifest.json` with durations and loudness gain.

---

## Supported Engines & Providers

Nothing is bundled. Add only the engines you want from **Model Hub → Download & Install** or via `tts-takes engine add <name>`:

| Engine | Type | Size (weights) | Highlights | Platforms | License |
|---|---|---|---|---|---|
| **`kokoro`** | Local · ONNX | ~353 MB | 82M params, 54 voices, 9 languages, voice blending, exact `[[emphasis]]` & IPA phonemes | macOS & Linux (CPU) | Apache-2.0 *(runtime MIT)* |
| **`chatterbox`** | Local · PyTorch | ~3.0 GB | ~500M params, natural rhythm, zero-shot voice cloning (`ref`), Perth AI watermark | macOS (MPS) & Linux (CUDA/CPU) | MIT |
| **`piper`** | Local · ONNX | ~126 MB starter | Tiny, instant deterministic CPU voices; native Turkish + English starter set | macOS & Linux (CPU) | GPL-3.0 *(1.3+; voices MIT/CC)* |
| **`qwen3-tts`** | Local · MLX / PyTorch | ~1.3 GB (MLX) / ~1.8 GB (0.6B PyTorch) | 0.6B / 1.7B, 9 speakers, 10 languages, natural-language style prompts & VoiceDesign | macOS Apple Silicon (`mlx-audio`) · Linux CUDA/CPU (`qwen-tts`) | Apache-2.0 |
| **`gemini-tts`** | Cloud · opt-in | 0 MB | 30 prebuilt voices, natural-language style prompts, explicit privacy consent required | macOS & Linux (Google API) | Gemini API terms |

> **Memory hygiene:** Each local engine runs as one shared background process (reused by Studio, MCP, and CLI) and automatically unloads after **3 minutes** of inactivity (`TTS_TAKES_ENGINE_IDLE`, or click **Unload** in the Studio header).

---

## Quick Start

### Local install (macOS & Linux)

Requires [uv](https://docs.astral.sh/uv/) (manages Python 3.10–3.13 automatically) and **Node.js 20+** (for building the Studio UI once):

```bash
git clone https://github.com/anlduzgun/tts-takes && cd tts-takes
uv tool install --python 3.11 --editable .
(cd web && npm ci --ignore-scripts && npm run build)
```

Launch the local Audio Lab Studio:

```bash
tts-takes listen
```

Studio opens in your browser, signed in. Each start makes a new private link: other accounts on this computer, and containers that can reach its port, cannot use Studio without it. To open a running Studio again, for example after closing the tab, run `tts-takes listen` again.

1. Open **Model Hub** and click **Download & Install** on any local engine (or add a cloud API key with explicit consent).
2. Try a quick line across ready engines right from **Quick Lab** on the home screen, or create a project with Audio Notebooks and a Production Script.
3. Prefer the terminal?

```bash
tts-takes engine add kokoro       # or: chatterbox, piper, qwen3-tts
mkdir my-narration && cd my-narration
tts-takes init                    # writes tts-takes.toml and a 6-line script.txt
tts-takes generate                # generates every missing take
tts-takes listen                  # opens this project in Studio
tts-takes export                  # writes takes/export/<id>.wav + manifest.json
```

### Run with Docker (Linux container)

> Recommended on **Windows** while native Windows support is in development.

This optional setup builds the Studio UI in Docker. Studio runs as a non-root user with Linux capabilities dropped and the port bound to the local machine. It requires no local Node.js or Python installation.

```bash
git clone https://github.com/anlduzgun/tts-takes && cd tts-takes
docker compose up --build
```

Then open the link Studio prints when it starts (`docker compose logs studio`): it signs your browser in and changes with each start. Projects persist in `./tts-takes-projects` (set `TTS_PROJECTS_DIR` to change it) and models persist in the `studio-home` volume.

---

## Working with AI Agents (Global MCP)

`tts-takes mcp` without a config path runs a **single global MCP server** covering every project registered in Studio (`~/.tts-takes/projects.toml`). Connect once and use it from any folder:

```bash
# Claude Code (user scope)
claude mcp add --scope user tts-takes -- "$(which tts-takes)" mcp

# Codex CLI
codex mcp add tts-takes -- "$(which tts-takes)" mcp
```

For **Antigravity**, **Cursor**, **Gemini CLI**, or any other MCP client, open **Settings → Agents & MCP** (`⌘K` / `Ctrl+K` → *Agents & MCP Setup*) for ready-to-copy JSON/TOML snippets with your machine's exact paths:

```json
{
  "mcpServers": {
    "tts-takes": {
      "command": "/path/to/tts-takes",
      "args": ["mcp"]
    }
  }
}
```

### How the Human + Agent loop works

1. **You listen & annotate:** Drag on a waveform and press `N` to leave timed feedback (`0.63–1.26s: "Give 'sun' a little more space"`), or click **Brief** on any cell/line to copy a structured Markdown summary.
2. **Your agent inspects & proposes:** Connected agents see your projects (`list_projects`), read notebooks (`list_notebooks`, `read_notebook`) and feedback (`listening_notes` with absolute WAV paths, timestamps, and acoustic metrics), optionally cut a padded WAV excerpt (`slice_audio`), and propose candidate forks (`fork_notebook_output`, `make_take`), timed notes (`add_region_note`), or structured critiques (`add_critique`).
3. **Live sync & human decision:** Changes appear in your open Studio tab within ~1.5 seconds without interrupting playback. Every agent take is tagged with the client's name (`claude`, `codex`, `antigravity`, `gemini`, `cursor`) and rationale; click **Compare with parent (A/B)**, **Try fix**, or **Dismiss**.

> **Guardrails built into MCP:** Agents cannot edit or delete your notes, cannot call a cloud TTS provider without your explicit Model Hub consent, and never pick or overwrite takes unless you ask.

*(Project-scoped `.mcp.json` setup is still available via `tts-takes connect-claude`.)*

---

## Project Layout, Git & Obsidian

Every project is a plain folder you own:

```text
my-narration/
├── tts-takes.toml              # project settings, Voice Cast ([[takes]]), [pronounce]
├── script.txt                  # plain text narration: [id] Text with [[emphasis]] | max 4.5
├── notebooks/
│   └── voice-exploration.lab.json   # Markdown, Synthesis & Blind A/B cells
├── lines/
│   └── 01.md                   # per-line Markdown note (pick, status, notes, history)
├── refs/                       # optional reference clips (only use voices with permission)
└── takes/
    ├── audio/01/kokoro.wav     # generated audio
    ├── audio/01/kokoro.json    # settings, seed, measurements, regions, critiques
    ├── log.jsonl               # append-only audit log of every event
    └── export/
        ├── 01.wav
        └── manifest.json       # durations, LUFS, linear gain, text & metadata
```

**Recommended `.gitignore` for a narration project** (keeps scripts, configs, notes, take recipes, and history in git while leaving large audio files out):

```gitignore
takes/**/*.wav
takes/export/
takes/.slices/
```

**Obsidian / Markdown vault integration:** Set `vault_note = "~/Documents/Notes/Projects/MyFilm/Voice-over.md"` in `tts-takes.toml` to keep an auto-updated project summary note in your vault (paths, picks, notes, and recent changes only—never audio files). The note must be a Markdown file (`.md`); tts-takes writes no other kind of file there.

**Projects from others.** A project's `tts-takes.toml` holds text, settings and voice clips. It cannot name a program to run an engine or a folder of model files (those are set on your computer, see below), and engines never import code from a project folder. An engine given as `"package.module:Class"` is imported only from packages already installed on this computer. Engines you add with `tts-takes engine add` are code, though: add them only from sources you trust.

### Script syntax & export manifest

```text
# Comments start with #
[open]  Look up on a clear night.
        Every star you see is a [[sun]].
        Some are so far away that their light left before you were [[born]].  | max 4.5
```

- `[id]` names a line (becomes the exported filename); unnamed lines auto-number `01`, `02`, …
- `[[word]]` marks emphasis (exact gain/pause timing in Kokoro; visual reminder elsewhere).
- `| max 4.5` flags takes longer than 4.5 seconds on the shared time axis.

`tts-takes export` (or **Export picks** in Studio) writes each picked `<id>.wav` plus `manifest.json`:

```json
{
  "generator": "tts-takes 0.5.0",
  "target_lufs": -18.0,
  "gain_applied": false,
  "lines": {
    "open": {
      "file": "open.wav",
      "dur": 1.84,
      "gain": 1.21,
      "lufs": -19.7,
      "peak_db": -4.1,
      "text": "Look up on a clear night.",
      "take": "cb-onyx-s107",
      "engine": "chatterbox",
      "seed": 1278
    }
  }
}
```

Pass `--apply-gain` (or toggle it in Studio) to bake the `-18 LUFS` level-matching gain directly into the exported WAVs (`gain: 1`).

---

## Where Files Go & Clean Removal

Nothing is written system-wide or inside the cloned repository. Run `tts-takes doctor` anytime to inspect active paths.

| What | Default location | Move it with |
|---|---|---|
| CLI tool | `uv tool dir` | — |
| Engine recipes & isolated venvs | `~/.tts-takes/engines/<name>/` | `TTS_TAKES_HOME` |
| Central model weights store | `~/.tts-takes/models/<name>/` | **Settings → Model Storage** or `TTS_TAKES_MODELS_DIR` |
| Project registry & presets | `~/.tts-takes/projects.toml`, `presets.json` | `TTS_TAKES_HOME` |
| Cloud API keys | macOS Keychain · Linux `~/.tts-takes/secrets.json` (`0600`) | Env vars (`GEMINI_API_KEY`, `GOOGLE_API_KEY`) take priority |

If an environment variable supplies the key, update or unset it and restart Studio. When Studio uses Keychain,
it verifies each saved key. If verification fails, Studio reports the error and does not copy the new key to a file.

Earlier downloads (`~/.cache/tts-takes/kokoro` and Hugging Face cache) are automatically detected and reused without re-downloading. **Settings → Model Storage** and **Model Hub** report real disk usage (weights + isolated environments) and let you uninstall cleanly (shared Hugging Face caches require explicit opt-in before deletion).

To remove `tts-takes` completely (your projects are never touched):

```bash
tts-takes engine stop
uv tool uninstall tts-takes
rm -rf ~/.tts-takes ~/.cache/tts-takes
```

---

## Adding Custom Engines

Every engine is a self-contained two-file folder (`engine.toml` + `adapter.py`), runnable via `tts-takes engine add path/to/my-engine/`:

- **`engine.toml`:** Declares settings, sliders, capabilities, packages, model files (with optional SHA-256 checksums), and optional `[platforms.<key>]` overrides (`apple_silicon`, `intel_mac`, `linux`, `darwin`, `windows`). See [`catalog/kokoro/engine.toml`](src/tts_takes/catalog/kokoro/engine.toml) and [`catalog/qwen3-tts/engine.toml`](src/tts_takes/catalog/qwen3-tts/engine.toml).
- **Packages:** Without a lock file, `packages` is installed as it resolves at install time. To pin every version and file hash, name a lock under `[runtime] lock` and write it with `uv pip compile --generate-hashes` (the catalog's own are written by [`scripts/update_locks.py`](scripts/update_locks.py)). The engine environment then holds exactly that file.
- **Keys:** Engine processes get no credentials from your environment (`*_API_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, cloud provider variables, the SSH agent). An engine that reads a key from the environment names it under `[auth] env_vars`.
- **Internet:** Engine processes run without internet (see below). Plain model files listed under `[[models.files]]` are downloaded by tts-takes before the engine starts. A Hugging Face model the adapter needs while it runs comes from `tts_takes_engine.fetch(repo)`, which has tts-takes download it, but only a repo the description pins to a commit (`[models] hf_repo` and `revision`, or `[models.revisions]`). An engine that must reach a service while it runs sets `[runtime] network = true`; `tts-takes doctor` and Model Hub then say it has internet.
- **`adapter.py`:** Subclasses `tts_takes_engine.Engine` and implements `load()` + `synth(text, settings, seed, phonemes=None) -> (mono_float32, sample_rate)`. Runs inside its own isolated venv over JSON lines (see [`engine/src/tts_takes_engine/host.py`](engine/src/tts_takes_engine/host.py)).

---

## Keyboard Shortcuts

| Key | Action |
|---|---|
| `Space` | Play / pause |
| `B` | Gapless A/B switch (`Shift`-click Play to pair) |
| `L` | Toggle BS.1770 loudness matching |
| `N` | Add timed listening note on selected waveform range |
| `J` / `K` | Move between takes (`1`–`9` plays directly) |
| `P` / `S` / `H` | Pick (script) / Star (notebook) / Hide take |
| `⇧↵` | Run synthesis cell / Quick Lab |
| `⌘K` / `Ctrl+K` | Command Palette |
| `?` | Show all shortcuts |

---

## Voices, Consent, Watermark & Licenses

### Model and engine safety

- Install engines from sources you trust. Engine adapters run code with your user permissions. Their separate Python environments isolate package versions. They still have access to local files.
- Engines run without internet, so a compromised package in an engine's environment cannot send your files anywhere. On macOS they run in the system sandbox. It blocks every network connection, including ports and DNS on this computer, except the engine's own socket, and it stops the engine from asking the system to open apps or addresses. On Linux (x86-64 and arm64, Docker included) a seccomp filter stops engine processes from opening any new socket and from tracing other programs. Windows has no such box yet. tts-takes downloads models itself, at the commit the engine's description pins, and checks every file against the hash Hugging Face lists for that commit. `tts-takes doctor` and Model Hub show whether each engine runs without internet. To give every engine internet, for example on a system where the box does not work, set `TTS_TAKES_ENGINE_INTERNET=1`. The box does not limit which files an engine reads or writes.
- Studio checks SHA-256 for new Kokoro and Piper starter downloads. Hugging Face models (Chatterbox, Qwen3-TTS) are downloaded at a fixed commit, and every file is checked against Hugging Face's hash for it. Chatterbox also checks all five managed files against its own SHA-256 list before loading, including cached weights. Run `tts-takes doctor` to check a Chatterbox installation. If a checksum fails, preserve your files and restore the affected model from its trusted source.
- `TTS_TAKES_CHATTERBOX_DIR`, set on your computer, selects your own trusted files outside catalog verification (a project file cannot). Older recognized stock adapters use the current checks in memory. Locally modified adapters keep their own behavior.
- Catalog engines install from hash-locked files: every package at one version, every file checked against its SHA-256, wheels only, and nothing else left in the environment. `tts-takes engine update <name>` brings an older installation to its lock, and `tts-takes doctor` reports an environment that has drifted from it.
- Chatterbox 0.1.7 and qwen-tts 0.1.1 pin older torch and transformers releases with known advisories. Their demo web UI (gradio) is left out of the environments. Each remaining advisory, and why it does not apply to synthesis from pinned weights, is listed in [`scripts/accepted-advisories.toml`](scripts/accepted-advisories.toml). Use trusted audio and models, and do not expose an engine environment as a network service.
- Studio answers only the page it serves. Other sites cannot frame it, load its audio or post forms to it. Pages on other local ports cannot do so either. Request bodies are size-limited before they are read.
- Studio answers only browsers signed in with its link (a new secret each start), so another account on the computer, or a container that reaches the port, gets nothing.
- A project file carries text, settings and voice clips, never a program or a model folder: `python` and `model_dir` under `[engines.<name>]` are refused there and set on your computer instead (`TTS_TAKES_<ENGINE>_PYTHON`, `TTS_TAKES_<ENGINE>_DIR` or the models folder in Settings). Engines never import code from the folder you start tts-takes in.

### Voice use

- **Voice consent:** Only clone a voice you have explicit permission to use. This repository ships **no voice recordings** of any person. The `kokoro:VOICE@SPEED` reference option generates synthetic reference clips locally without copying any real person's voice.
- **Chatterbox watermark:** Chatterbox embeds Resemble AI's inaudible Perth watermark on every take. `tts-takes` preserves it (including after `deepen`) and offers no option to disable it. Use `tts-takes watermark FILE…` (in the Chatterbox environment) to inspect files.
- **Disclosure:** Disclose synthetic narration wherever your audience or platform expects it.

`tts-takes` itself (Copyright © 2026 [@anlduzgun](https://github.com/anlduzgun)) is licensed under the **GNU Affero General Public License v3.0 or later (`AGPL-3.0-or-later`)** — see [LICENSE](LICENSE) and [NOTICE](NOTICE):

- **Using the software:** Commercial use is allowed. If you modify, distribute, or host `tts-takes` as a network/SaaS service, you must preserve attribution/copyright notices and release your source code under AGPLv3.
- **Audio you generate:** The AGPLv3 license applies only to the `tts-takes` software—not to the `.wav` files you synthesize with it. Generated audio can be used commercially according to the license and terms of the TTS engine, voice weights, or cloud provider you choose.

`tts-takes` bundles no models or engines. Third-party engines and weights you choose to install carry their own licenses:

| Component | What it is | License | Source |
|---|---|---|---|
| `kokoro-onnx` / Kokoro-82M | Runtime + ONNX weights (~353 MB) | MIT (runtime) · Apache-2.0 (model) · *eSpeak NG / phonemizer deps are GPL-3.0-or-later* | [thewh1teagle/kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) · [hexgrad/Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) |
| `chatterbox-tts` & weights | Code + weights (~3.0 GB) + Perth | MIT *(retired research code; deps include pykakasi GPL-3.0, soxr LGPL-2.1)* | [resemble-ai/chatterbox](https://github.com/resemble-ai/chatterbox) · [ResembleAI/chatterbox](https://huggingface.co/ResembleAI/chatterbox) |
| `piper-tts` & voices | Runtime + ONNX voice files (~63 MB each) | MIT ≤1.2 · **GPL-3.0** ≥1.3 (catalog installs ≥1.2.0 → GPL-3.0) · per-voice `MODEL_CARD` (MIT/CC) | [OHF-Voice/piper1-gpl](https://github.com/OHF-Voice/piper1-gpl) · [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices) |
| `qwen-tts` / `mlx-audio` & Qwen3-TTS | PyTorch (Linux) & MLX (Apple Silicon) + weights | Apache-2.0 (`qwen-tts` & model) · MIT (`mlx-audio`) | [QwenLM/Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) · [Blaizzy/mlx-audio](https://github.com/Blaizzy/mlx-audio) |
| Google AI Studio (Gemini TTS) | Opt-in cloud TTS API | Google Gemini API Terms | [ai.google.dev](https://ai.google.dev/) |

---

## Status & Contributing

- **Tested platforms:** **macOS** (Apple Silicon) and **Linux** (ARM64 and x86-64, including Docker). On Linux desktops, open-folder actions use `xdg-open` / `gio`; for `qwen-tts` on Linux, install `sox` via your package manager if prompted. **Windows** support is in development.
- **Changelog:** See [CHANGELOG.md](CHANGELOG.md).
- **Contributing:** Issues, engine adapters, and PRs are welcome—see [CONTRIBUTING.md](CONTRIBUTING.md).
