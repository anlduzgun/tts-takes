# Changelog

## Unreleased

- Retired the original HTML listening server. `tts-takes listen` now always opens Studio. Existing `/p/<id>/`
  bookmarks redirect to the same project, and older scripts can still pass `--legacy`.
- Removed unused Studio client helpers, the unused WaveSurfer dependency, obsolete screenshots and unused
  showcase styles and icons. TypeScript now checks for unused local declarations and parameters.

- Pinned the Piper starter voices and all seven Qwen3-TTS choices. Verified Chatterbox weights before loading
  and added a checksum check to `doctor`. Interrupted or invalid file downloads preserve existing files.
- Limited cloud credentials inherited by local workers. MCP setup saves only connection settings and preserves
  unrelated servers. Invalid configuration files and symbolic links are left untouched.
- Pinned GitHub Actions and Docker base images, restricted Pages write access to deployment, and added weekly
  dependency checks. The optional Studio container uses hash-checked Python packages and drops Linux capabilities.
- Added regression tests for agent-created takes, export, failed generation, engine isolation and model integrity.
  CI measures Python branch coverage including engine subprocesses.

- Studio checks the scheme, host and port of browser requests that change data. Studio and MCP only use custom
  engine classes declared by the current project, even when another project has already loaded the class.
- Studio verifies Keychain updates before confirming a save. If verification fails, it reports the error and
  keeps the new key out of the local file. Environment overrides are shown in Model Hub.
- Reference audio requests stay inside the project’s reference folder. Vault notes require Markdown, and
  local engine processes check ownership and permissions on their default socket directory.

- Studio sends a strict Content-Security-Policy, refuses framing (`frame-ancestors 'none'`, `X-Frame-Options`), and
  answers only its own page (Fetch Metadata): another site, or a page on another local port, cannot frame it, load
  its audio or post a form to it. API responses are not cached, the OpenAPI description and the Server header are
  gone, and request bodies are limited (1 MB; 50 MB for a reference clip) before they are read.
- Catalog engines install from hash-locked, wheel-only lock files (`[runtime] lock`) with `uv pip sync`, for macOS
  (Apple Silicon and Intel), Linux and Windows. Chatterbox and Qwen3-TTS no longer install gradio's web server.
  `engine update` reinstalls the lock instead of upgrading; `doctor` reports drift. `scripts/update_locks.py` writes
  and checks the locks (CI on every push); `scripts/audit_locks.py` audits all of them weekly, with accepted
  advisories that expire. Dependabot now also covers the web app's npm packages, with a 7-day cooldown.
- **Engines run without internet.** On macOS they run in the system sandbox, on Linux behind a seccomp filter. A
  compromised package in an engine's environment can no longer send anything out, or ask the system to open an app
  or address for it. tts-takes downloads models itself: Model Hub, and any model an engine asks for while it runs
  (`tts_takes_engine.fetch`), only at the commit the engine's description pins. Every file is checked against the
  hash Hugging Face lists for that commit. Files go to a hidden folder and move into place only when all of them are
  there. Nothing from an engine's environment runs with internet, the Hugging Face token never reaches engines, and
  `HF_ENDPOINT` is honoured. `tts-takes doctor` tests the box, and Model Hub shows each engine's status.
  `[runtime] network = true` (for an engine of your own) or `TTS_TAKES_ENGINE_INTERNET=1` turns it off. Not on
  Windows yet.
- Studio opens only with its link: each start makes a new secret that `tts-takes listen` uses to sign the browser
  in (an HttpOnly, SameSite=Strict cookie per port). Other accounts on the computer and containers that reach the
  port get nothing but `/healthz`. With Docker the link is in `docker compose logs studio`.
- **Project files can no longer set `python` or `model_dir`** under `[engines.<name>]`: a project someone sends you
  could otherwise run its own program or load unchecked model files. The project still opens; starting the engine
  says where the setting goes instead (`TTS_TAKES_<ENGINE>_PYTHON`, `TTS_TAKES_<ENGINE>_DIR`, or the models folder in
  Settings). Engines, their checks and `python -m tts_takes` never import modules from the folder they start in.
- Engine processes no longer inherit credentials recognised by name (keys, tokens, secrets, passwords, cloud and SSH
  agent variables), only those their `engine.toml` declares under `[auth] env_vars`. **Custom engines** that read a
  key from the environment must now declare it there.

## 0.5.0 — Audio Lab v2

- **Platforms.** Tested on macOS and Linux. Windows support is in development.
- **Qwen3-TTS on Linux (PyTorch) and Apple Silicon (MLX).** `qwen3-tts` now adapts automatically per platform via `[platforms.<key>]` in `engine.toml`: Apple Silicon Macs keep `mlx-audio` (~1.3 GB 4-bit MLX), while Linux uses the official `qwen-tts` PyTorch backend (`Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice` default ~1.8 GB, plus `1.7B-CustomVoice` and `1.7B-VoiceDesign`, CUDA GPU with `sdpa` or CPU fallback).
- **Linux desktop.** Open project, model and export folders from Studio. Shortcut hints follow your keyboard.
  Model Hub explains where cloud keys are saved.
- **First launch.** Wait for the local studio to respond before opening the browser.
- **Notebook reliability.** Keep successful outputs when a later voice fails. Allocate notebook names under the
  project lock, preserve restorable names, and find audio and references in folders with square brackets.
- **Agent checks.** MCP uses UTF-8 pipes, rejects malformed parameters without closing the session,
  and has concurrent writer tests.

- **Listening in the studio.** Narration and aligned waveforms lead each cell. Open **Details** to compare timing,
  loudness, pitch, seeds and settings. Click a colored marker to read its note, or drag to add a note beside a range.
  The player appears when you select audio. Toggle **Match loudness** directly in the player or press **L**.
- **Voice selection.** Add voice offers Single voice, Multiple voices and Variations. Chatterbox lists its built-in
  voice, project clips and available Kokoro references. Switching back to the built-in voice clears the prior prompt.
- **Model Hub.** Details now groups specifications into labeled rows. Piper links to OHF-Voice/piper1-gpl,
  including on installations with older catalog metadata. The local engine count aligns with its icon.
- **Quick Lab and Model Hub.** Choose engines before generating a line. Local engines start selected and cloud
  engines require both consent and selection. **Preview** plays a sample with a ready engine. Fixed previews for
  engines running in their own Python environment without a project.

- **Work with any agent: you decide, the agent proposes.** `tts-takes mcp` without a config serves every project in
  `~/.tts-takes/projects.toml`. Every tool takes an optional `project` (id, folder, config path or title). Connect it
  once from **Settings → Agents & MCP** (`⌘K` → *Agents & MCP Setup*), which has ready-to-copy setup for Claude Code,
  Codex CLI and Antigravity/Cursor (MCP JSON). The data comes from `GET /api/agents/config`. The server records which
  client is connected (`claude`, `codex`, `antigravity`, `gemini`, …) and tags that agent's takes, notes and messages
  with its name, not always "claude". New tools: `list_projects`, `list_notebooks`, `read_notebook`,
  `add_notebook_cell`, `fork_notebook_output`, `add_region_note`, `add_critique` and `slice_audio`. `slice_audio`
  writes a padded excerpt to `<out>/.slices/` for audio-capable tools. `listening_notes` now includes absolute audio
  paths, measurements, settings, author and critiques. Agents never use a cloud engine without your consent.
- **Agent critiques and candidate takes.** Agents can leave structured critiques on a notebook output or script take
  (`critiques[]`: summary, optional time range, suggested settings/text/engine). Open the sparkles beside a take to see suggestions. **Try
  fix** forks it with the suggestion and marks the critique applied, and **×** dismisses it. Takes and region notes
  made by an agent show the agent's name, and agent takes show the agent's reason for making them. **Compare with
  parent (A/B)** plays the agent's take against the take it came from. **Copy brief** on a notebook cell or script line
  copies a Markdown summary (text, outputs, paths, timed notes, open critiques) to paste into any agent.
- **Changes from outside show up live.** While a page is open, the studio watches each project's config, script,
  `log.jsonl`, notebooks and line notes. When an agent, the terminal or your editor changes one, the page reloads its
  data without stopping playback. New endpoint: `POST /api/projects/{pid}/critiques/status`.
- **Notebook cells.** Use **+ Add cell** in the notebook header to append a fresh synthesis cell with the last voice settings. The controls below each cell insert synthesis, note or blind comparison cells in place.
- **Speech playback speed.** Solo, queued and A/B playback use local pitch-preserving time stretching at slower and faster speeds. Seeks, loops and feedback stay in the original recording’s timeline.
- **Timed listening notes.** Drag on a notebook output or script take, then press `N` to add feedback. Replay a saved range, edit its text or timing, or remove it. Notes follow the recording when promoted to the script. The MCP tool `listening_notes` returns feedback with audio paths and timestamps.
- **One model store, one-click setup.** New model files go to `~/.tts-takes/models/<engine>/`. You can change the folder in **Settings → Model Storage** or with `TTS_TAKES_MODELS_DIR`. Files downloaded by earlier versions (`~/.cache/tts-takes/kokoro`, Chatterbox in the Hugging Face cache) are found and reused, never downloaded again. **Download & Install** in Model Hub makes the environment and downloads the weights in one job with live progress, and **Cancel** stops it without leaving partial files. Model Hub and Settings show each engine's real disk use (weights and environment) and can delete the weights or uninstall everything. New endpoints: `POST /api/hub/engines/{name}/setup`, `POST /api/jobs/{id}/cancel`, `DELETE /api/hub/engines/{name}/weights`, `DELETE /api/hub/engines/{name}?include_weights=true` and `GET /api/hub/storage`.
- **Two more local engines.** **Piper TTS (ONNX)** (`piper`) has native Turkish and English voices that run instantly on CPU, with a ~126 MB starter set. **Qwen3-TTS (MLX)** (`qwen3-tts`) is for Apple Silicon and has preset speakers, natural-language style prompts and VoiceDesign models. Both replace their former preview-only entries in the comparison list. Voice lists for both come from disk or the adapter's own list, so no engine process is started.
- **Simpler review controls.** Larger quick actions and a labeled menu give the waveform more space. The player identifies the actual take and voice, shows A/B only for a distinct pair, and offers one-click loudness matching. Cloud keys live in Model Hub and language coverage is presented consistently across engines.

- **Audio Lab Studio (`web/` + FastAPI backend):** Replaced the legacy single-file HTML view with a local React + TypeScript + Tailwind + interactive waveform studio served directly on `http://localhost:8765` by `tts-takes listen` (keep `--legacy` for the old HTML page). Includes dark/light studio theme, Web Audio BS.1770 LUFS level-matched playback, instant A/B slot toggle (`B`), and real-time SSE job & install progress.
- **Model & Provider Hub:** Unified comparison view (Cards + Comparison Matrix) for open-source local models (parameter count, disk size, RAM, Apple Silicon speed, languages, cloning, license) and cloud TTS providers, with explicit user-confirmed 1-click engine install, weight downloads, RAM stop controls, and in-hub voice auditions.
- **Google AI Studio (Gemini TTS) ready out of the box:** Builtin `gemini-tts` adapter (`catalog/gemini-tts/`) supporting `gemini-2.5-flash-preview-tts`, `gemini-2.5-pro-preview-tts`, `gemini-3.8-flash-tts`, and `gemini-3.8-flash-lite-tts` with all 30 prebuilt voices, natural-language style direction prompts, live connection verification, and secure API key storage via macOS Keychain or `GEMINI_API_KEY` (never written into project folders).
- **Jupyter-style Audio Notebooks (`notebooks/*.lab.json`):** Cell-based experimentation (`Markdown`, multi-model `Synthesis` with `Shift+Enter`, and `A/B Blind Arena`), interactive waveforms, inline `Tweak & Fork`, reusable Global Voice Presets (`~/.tts-takes/presets.json`), and 1-click **Promote to Script**.
- **Zero-TOML project & file management:** Guided New Project wizard, local folder browser, visual Voice Cast (`[[takes]]`) editor, drag-and-drop Reference Audio (`refs/`) uploader, Play Full Cut preview, and custom export folder picker with Reveal in Finder.
- **Instrument-grade UX overhaul (Antigravity + Claude Code Opus):** High-DPI `<canvas>` waveforms with zero 60fps React re-renders, shared time-axis stacked take lanes (with internal pauses, unified `max` dashed line, nested lineage tree, and live setting-diff chips), dual-`AudioBuffer` 8 ms gapless A/B crossfade with relative alignment and drag-to-loop region, waveform Transport Bar during review with live applied-gain readout (`+dB`), `Quick Lab` single-step home prompt (`POST /api/scratch/run`), anchored inline Target Popover with Multiple voices and Variations, inline Tweak Drawer, truly blind shuffled A/B Arena, roving keyboard focus (`J/K`, `1-9`, `P`, `S`, `H`, `F`, `R`, `B`, `L`, `?`), `⌘K` Command Palette, 6-second Undo bars with `.trash` soft-delete restore, and 3-section Model Hub with unticked-by-default cloud consent.
- **Performance & RAM stabilization (Antigravity + Claude Code Fable):** Fixed Chatterbox Apple Silicon MPS memory leak (`torch.inference_mode()`, tensor release, `gc.collect()`, `torch.mps.empty_cache()`, single reused PerthNet watermarker), eliminated per-request Hugging Face subprocesses and Kokoro daemon spawns when loading Model Hub/projects (disk snapshot check + stdlib `zipfile` voice listing + 5 s TTL cache), reduced default engine idle timeout to 180 s, added live engine RSS MB pill + 1-click Unload in the top bar, added `ETag`/`304`/1h audio caching without re-parsing `Project()` per byte-range chunk, and separated `<Sparkles>` generate icons from `<Play>` audio playback icons.

## 0.4.0

- The engines' packages are pinned to the versions tts-takes was tested with (`chatterbox-tts==0.1.7`,
  `kokoro-onnx==0.6.1`), and Chatterbox's weights to one fixed revision on Hugging Face, so a new release cannot
  change the voice or break the adapter unnoticed. To try newer ones, change your copy of the engine's `engine.toml`.
- Kokoro's model files follow `XDG_CACHE_HOME` when it is set; a download shows its progress in the terminal.
- README: where every file goes (engines, models, projects), how to remove tts-takes completely, and what of a project
  to keep in git.
- **A note in your notes vault**: `vault_note = "path/to/note.md"` in the config, and tts-takes keeps a note there
  about the project, written again with every change: where its files are, lines picked, every line with its pick,
  the picked file and your notes, what waits for Claude, the latest changes. Paths only, no audio. Only its marked
  part and its `picked` / `tts-takes` keys are rewritten; the rest is yours.
- Line notes link to the audio relative to the note (`![[../takes/audio/a/k.wav]]`), also when `out` is outside the
  project (before, such notes showed only the path). `tts-takes migrate` writes the notes' tts-takes parts again.
- The notebook's messages are events in `log.jsonl` now (`messages.json` is turned into them, with their times).
- Notes and hidden takes changed by hand in a line's note are logged too, like picks (`how: in the note`).
- `tts-takes migrate [CONFIG] [--all] [--check]` turns older projects' files into today's now, or says what would
  change (opening a project still does it by itself).
- Claude's `overview` of one line includes the line's history.
- **A note per line**, `lines/<id>.md` next to the script: pick, status and hidden takes in the front matter, notes
  as `- take: text` under `## Notes`, and a part tts-takes writes with the line's text, its takes (with `![[...]]` to
  play them in Obsidian) and their history. Picks, notes and hidden takes are kept there now instead of
  `picks.json`, `notes.json` and `hidden.json` (turned into notes the first time a project is opened; the old files
  are kept). Change `pick` in a note and the page follows; the change is logged. tts-takes only touches its own keys
  and marked parts, so whatever you add to a note stays.
- Every take now has its own readable `.json` next to its `.wav` (`audio/<line>/<take>.json`) instead of one big
  `takes.json`. A project from before is split the first time it is opened; the old file is kept in
  `.tts-takes/old/`.
- `log.jsonl` in the takes folder records every change, one line each and never rewritten: takes made, kept aside or
  renamed, picks (with the take picked before), notes, hidden takes, notebook messages, script edits and exports,
  with who did it and when.
- The studio forgets a project that was taken off the list or whose folder is gone, instead of failing on it.
- **One studio for every project.** `tts-takes listen` outside a project opens a home page of all projects: lines
  picked, lines whose text changed or without takes, notes waiting for Claude, the latest notebook message, takes
  being made. A project's page is now at `/p/<id>/`, with a link back. `listen` in a project while the studio runs
  opens that project in it instead of failing on the port.
- Projects are listed in `~/.tts-takes/projects.toml`, added when used (`init`, `generate`, `listen`, ...) or from
  the home page, which can also create one. `tts-takes projects [add|remove PATH]`; `tts-takes init --title`.
- The studio only answers to local addresses and only accepts changes sent as JSON, so another website open in the
  browser cannot change a project through it.
- **Edit the script on the page**: change a line's text and `max`, add a line, move or delete one (`e`). The page
  writes `script.txt`, keeping comments and the other lines as they were. `edit_script = false` in the config makes
  the script read-only on the page (for scripts made from another file).
- No take is lost when a line's text changes: the takes of the old text are marked *old text*, and
  **New takes for this text** (`g`) or `tts-takes generate` keeps them as `take~2`, … (with pick and note) before
  making the config's takes again. Earlier, `generate` overwrote them. New takes record the script's text they were
  made from (`line_text`). `tts-takes status` lists lines whose text changed; `export` warns about picked takes of an
  older text and writes `old_text` in the manifest.
- A line without takes has a **Make takes** button on the page.
- Internal: all project state (takes, picks, notes, hidden takes, messages) is read and written through one place,
  `project.store` (store.py), and every write names who made it. Nothing changes on disk yet; this prepares readable
  per-line files and a history of who did what.
- `tts-takes export --to DIR` reads DIR from the current folder, like any path typed on the command line (it was read
  from the config's folder).
- **Installing changed.** tts-takes comes with no engine: install the command with `uv tool install --editable .`, then
  `tts-takes engine add kokoro` and/or `chatterbox`. The `[kokoro]` and `[chatterbox]` extras and the `.venv-<engine>`
  folders in the repository are no longer used. `tts-takes init` comments out the example takes of engines that are
  not installed and says how to add them.
- `tts-takes engine add NAME|FOLDER` installs an engine under `~/.tts-takes/engines/<name>/` (`TTS_TAKES_HOME`) in its
  own environment, made with uv, after showing what it installs and its licence; `engine remove` and `engine update`
  (which keeps your edited files as `.bak`) go with it. `tts-takes engines` shows where each engine runs from.
- An engine is now a folder: `engine.toml` and `adapter.py` (Kokoro and Chatterbox in `catalog/`).
- Model files listed in a description are downloaded in one place, after asking, and checked against their SHA-256
  (Kokoro's adapter no longer downloads anything itself).
- `tts-takes-engine` is its own small project in `engine/`, installed into each engine's environment. With pip:
  `pip install -e ./engine -e .`; uv finds it by itself.
- Each engine now runs as one long-lived process that keeps its model loaded, shared by the page, Claude's MCP server
  and the terminal (over a local socket). Only the first take waits for the model; Chatterbox's second run of the same
  command took 7 s instead of 32 s. It stops after 10 minutes without use (`TTS_TAKES_ENGINE_IDLE`).
  `tts-takes engines` lists the engines and which are running; `tts-takes engine stop` frees their memory.
- The engine side is a separate small package, `tts_takes_engine` (adapter base class, protocol, emphasis and
  trimming), which does not import tts-takes. Adapters get their description as `self.spec`. `tts_takes.worker` and
  the `.jobs/` files are gone. Engines written for earlier versions still import `Engine` and `ask` from
  `tts_takes.engines`.
- Engines are described in TOML files (`catalog/kokoro.toml`, `catalog/chatterbox.toml`, or
  `~/.tts-takes/engines/<name>/engine.toml`): settings, controls, capabilities, packages and model files. The main
  process reads these and no longer imports engine code; voice lists come from the engine's own environment. Nothing
  changes for projects. Engines given as `"package.module:Class"` without a description work as before.
- `tts-takes doctor` checks every described engine the same way, from its description.
- `tts-takes voices` works from any environment (it asks Kokoro's).
- Python 3.10: `tomli` is now installed (it was imported but missing from the dependencies).
- `tts-takes doctor` no longer crashes in a folder without `tts-takes.toml`: it now finds each engine's Python
  (`TTS_TAKES_<ENGINE>_PYTHON`, then `.venv-<engine>`) without a config too, and reports whether it is installed.

## 0.3.0

- The notebook: Claude's answers on the page carry buttons that play the takes it made, compare each with the take it
  came from (A/B), or pick it. Messages are numbered and show which ones an answer replies to.
- A/B on any take made from another one (`b`), and Hide/Restore for takes you are done with (`h`); hidden takes are kept
  and can be shown again per line.
- `tts-takes doctor` checks what is installed and what is missing; `tts-takes connect-claude` writes the project's
  `.mcp.json`.
- "Copy prompt for Claude Code" in the notebook.
- Lint (ruff), formatting, and tests on Linux and macOS with Python 3.10–3.13 in CI.

## 0.2.0

- Tweak panel: change any setting, the voice (also blends), the text or Kokoro's phonemes, and get a new take next to
  the old one.
- Emphasis for Kokoro: raise the `[[marked]]` words and put a beat of silence before them, using Kokoro's own timings.
- `tts-takes mcp`: an MCP server so Claude Code can read the takes and your messages, make takes and answer on the page.
- Measurements now include pauses inside a take and a rough pitch.

## 0.1.0

- Generate takes with Kokoro and Chatterbox, listen and pick on a local page, export with a manifest.
