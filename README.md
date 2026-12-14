# tts-takes

Make several takes of every line of a narration with local text-to-speech, listen to them side by side in your browser,
pick the best one per line, and export the picks with a manifest that a video editor, a game or a web page can read.

Speech models are uneven: the same line comes out natural in one take and rushed or oddly stressed in the next. The
reliable fix is the one a voice director uses: record a few takes and choose by ear. This tool does the tedious parts:

- **generate** every line with every take you define: different engines (Kokoro, Chatterbox; others can be added),
  voices or reference clips, `speed`, `exaggeration`, `cfg`, seeds;
- **listen** on a local page: the takes of a line next to each other, with waveform, length, loudness, pitch, keyboard
  shortcuts, level-matched playback (so the louder take does not win just for being louder), and notes;
- **tweak** any take on the page: move a slider, change the voice, the text, the phonemes or the emphasis of a word,
  and get a new take next to the old one to compare;
- **keep a notebook with Claude Code** (or another MCP client): write on the page what you hear ("line 3 rushes the
  end"); when you tell Claude to, it reads the notebook and the takes' measurements, makes new takes, and answers in
  the notebook with buttons that play them or compare them A/B with the take they came from;
- **export** the chosen takes as `<id>.wav` plus `manifest.json` with each file's duration and the gain that brings
  it to a common loudness.

Local engines keep text and audio on your computer. Cloud voices send text and style instructions to the provider with your consent.

![The listening page: one row per line, takes side by side](docs/screenshot.jpg)

## Install

**Tested on macOS and Linux.** Windows support is in development.

Install [uv](https://docs.astral.sh/uv/) and Node.js 24 LTS with npm. uv can install Python 3.10–3.13 for you.
Run the following commands from a terminal. Keep the checkout in place because the installation is editable.

```bash
git clone https://github.com/anlduzgun/tts-takes
cd tts-takes
uv tool install --python 3.11 --editable .   # the `tts-takes` command (about 100 MB)
npm --prefix web ci
npm --prefix web run build
tts-takes listen
```

tts-takes comes with no speech engine. Add the ones you want; each gets its own environment under `~/.tts-takes`, so
engines that need different package versions (Kokoro and Chatterbox need different numpy) never clash:

```bash
tts-takes engines                  # what there is
tts-takes engine add kokoro        # small and fast: ~130 MB of packages, then 353 MB of model files on first use
tts-takes engine add chatterbox    # more natural, slower, larger: ~1 GB incl. PyTorch, then 3 GB of weights on first use
tts-takes engine add piper         # tiny, instant on CPU, native Turkish + English voices: ~126 MB of voices
tts-takes engine add qwen3-tts     # Qwen3-TTS through MLX (Apple Silicon), style prompts: ~1.3 GB of weights
```

On the page, **Model Hub → Download & Install** does both steps in one job: it makes the engine's environment, then
downloads its model files, after showing their size, licence and destination folder. The job can be cancelled at any
point, and nothing half-finished is left behind.

`tts-takes doctor` shows what is installed and what is missing, with the fix for each. (To run an engine from an
environment of your own instead, set `python = "..."` under `[engines.<name>]` in the config.)

**On macOS and Linux, each engine runs as one process that keeps its model loaded**, shared by the page, Claude and the terminal, so only
the first take after a while waits for the model (Chatterbox: about 20 s). It stops after 3 minutes without use and
frees its memory. `tts-takes engines` shows which are running, `tts-takes engine stop` stops them now, and
`TTS_TAKES_ENGINE_IDLE=0` stops each one right after use.

**Model files are downloaded only after you say yes.** On first use each engine names what it needs, where from, how
big and under which licence, and asks. `--yes` skips the question for scripts. Files with a known SHA-256 sum (Kokoro's)
are checked against it. The engines' packages and Chatterbox's weights are pinned to the versions tts-takes was tested
with, so a new release cannot change the voice or break a take unnoticed.

### Where files go, and removing them

| What | Where | Size | Move it with |
|---|---|---|---|
| The `tts-takes` command | uv's tool folder (`uv tool dir`) | ~100 MB | |
| Each engine's description and Python environment | `~/.tts-takes/engines/<name>/` | Kokoro ~130 MB, Chatterbox ~1 GB | `TTS_TAKES_HOME` |
| The home page's project list | `~/.tts-takes/projects.toml` | tiny | `TTS_TAKES_HOME` |
| Every engine's model files (the model store) | `~/.tts-takes/models/<name>/`; Hugging Face models in `~/.tts-takes/models/<name>/<owner>--<repo>/` | Kokoro 353 MB, Piper ~126 MB, Qwen3-TTS ~1.3 GB, Chatterbox ~3 GB | **Settings → Model Storage**, `TTS_TAKES_MODELS_DIR`, or one engine's folder with `TTS_TAKES_<ENGINE>_DIR` / `model_dir` under `[engines.<name>]` |
| Everything of a project: takes, line notes, log, export | the project's folder (`takes/`, `lines/`) | ~100–300 KB per take | `out` and `lines` in its config |

Model files downloaded by earlier versions are still found where they are and never downloaded again: Kokoro's in
`~/.cache/tts-takes/kokoro/` (`$XDG_CACHE_HOME/tts-takes/kokoro/` if set), Chatterbox's in the Hugging Face cache
(`~/.cache/huggingface/hub/models--ResembleAI--chatterbox/`). **Settings → Model Storage** and Model Hub show how much
each engine takes on disk (weights and environment) and remove either with two clicks. Weights in the shared Hugging Face
cache are deleted only when you ask for that explicitly, because other programs may use them. Changing the models
folder does not move files that are already downloaded.

Nothing is written anywhere else (nothing in this repository's folder, nothing system-wide). `tts-takes doctor` shows
the folders in use. To remove tts-takes completely:

```bash
tts-takes engine remove kokoro && tts-takes engine remove chatterbox
uv tool uninstall tts-takes
rm -rf ~/.tts-takes ~/.cache/tts-takes   # environments, the model store and older Kokoro downloads
rm -rf ~/.cache/huggingface/hub/models--ResembleAI--chatterbox   # older Chatterbox downloads, unless another program uses them
```

Your projects stay where they are.

## Quick start

```bash
mkdir my-narration && cd my-narration
tts-takes init            # writes tts-takes.toml and script.txt (a six-line example)
tts-takes generate        # every line × every take; run it again later and it only makes what is missing
tts-takes listen          # opens this project's page in the studio, http://localhost:8765
```

The example asks for two Kokoro and three Chatterbox takes of each line. If you installed only one engine, delete the
`[[takes]]` of the other from `tts-takes.toml` first. On an Apple M-series Mac, Kokoro needs about a second per line and
Chatterbox about seven.

In Audio Lab, use `J` and `K` to move between takes and `1` through `9` to play a take. Press `P` to pick a script take.
Open **?** for the other shortcuts. The older listening page has its own shortcuts under `tts-takes listen --legacy`.

```bash
tts-takes export          # → takes/export/open.wav, 02.wav, … and manifest.json  (or press "Export picks")
```

Picks, notes and hidden takes are saved as you go, so you can stop and come back.

**In git**, keep what is small and tells the story, and leave the audio out (a take is 100–300 KB; it can be made again,
and the export is what you ship):

```gitignore
takes/**/*.wav
takes/export/
```

That keeps `script.txt`, `tts-takes.toml`, `lines/` (picks and notes), each take's `.json` (how to make it again) and
`takes/log.jsonl` (the history). The `.tts-takes/` and lock files in `takes/` are small and harmless either way.

### Review a recording

On the home screen, type a line in **Quick Lab**, select the engines you want to hear and click **Hear it**.
Local engines start selected. Cloud engines require consent in **Model Hub** and explicit selection in Quick Lab.
Use **Preview** in Model Hub to hear a sample without creating a project.

In an Audio Notebook, **+ Add cell** at the top appends a blank synthesis cell with the last voice settings.
The same button between cells inserts a new experiment there. Open **Details** for timing, loudness, pitch,
seed and settings. The Production Script has one **Details** button for all lines.

Use **Add voice** to configure a single voice, choose **Multiple voices** for a side-by-side comparison, or
try several values for one setting in **Variations**. Chatterbox has one built-in voice. You can also choose
project recordings or generate synthetic references from a ready Kokoro engine. Only use recordings with permission.

Use the speed selector in the player to listen at 0.75× to 1.5×. The player keeps the original pitch
and the timestamps of your notes. It processes speech locally and uses the browser’s built-in speed control
for recordings over three minutes or if the local processor is unavailable. The WAV files stay unchanged.

In an Audio Notebook or Production Script, drag across the waveform to loop a phrase. Choose **Add note** or
press `N`, write what you want to change, then press Enter. You can adjust the start and end in seconds.
Click the colored bar under a waveform to open its note. Click the timestamp to replay it or the text to edit
or delete it. The speech bubble beside the take opens all notes and lets you add feedback on the whole recording.

Play one take and Shift-click Play on another to compare. Press `B` to switch between them. The **…** menu also
lets you pin A and B, hide a take, or generate a variation. Use **Match loudness** or press `L` to toggle level matching.
To connect a cloud provider, open **Model Hub → Cloud & API keys**. Providers marked **Planned** are unavailable.
Gemini TTS accepts a key here on both macOS and Linux. You can also set `GEMINI_API_KEY` or `GOOGLE_API_KEY`
before starting Studio. Environment variables take priority over saved keys.

Studio saves keys outside your projects. It uses Keychain on macOS when available. On Linux, or if Keychain
is unavailable, it uses `~/.tts-takes/secrets.json` (plain text, owner-only permissions `0600`).

Notebook feedback lives in `notebooks/*.lab.json`. Promoting an output copies its timed notes into the new
script take. Each script take stores its ranges in the JSON file beside the WAV and shows them in `lines/<id>.md`.
The MCP tool `listening_notes` returns annotated takes with their audio paths, whole-take notes and
`regions` (start and end in seconds, plus text). Reading notes does not send audio to a provider.

### A note per line, `lines/<id>.md`

Every line of the script has a note next to it, written in Markdown so it reads well in any editor and in Obsidian:

```markdown
---
line: "03"
status: picked
pick: cb-onyx-s107
hidden: [cb-default]
max: 4.5
tags: [tts-takes]
---

> Some are so far away that their light left them before you were **born**.

## Notes
- cb-onyx-s7: "born" is swallowed

## Takes        (a table: every take, what it was made with, its length and loudness, ![[audio]] to play it)
## History      (who made, picked, noted or changed what, and when)
```

The page and Claude read and write these notes. You can too: change `pick` (or `hidden`, or `status`) and the page
follows within seconds; write a note as `- take: text` under `## Notes`. Changes you make in a note (pick, notes,
hidden takes) go into the log and the note's history like any other, marked *in the note*. Add
anything else you like, anywhere. tts-takes only changes its own keys in the front matter and the parts between its
`<!-- tts-takes:... -->` marks. A status you set yourself (say `locked`) is kept.

Every take has a readable `.json` next to its `.wav` (`takes/audio/<line>/<take>.json`): engine, settings, seed, the
text it read, who made it and from which take, its measurements. Everything that happens is added to
`takes/log.jsonl`, one line per event: who picked what and what was picked before, notes, script edits, takes made
or kept aside, exports, and the notebook's messages (the notebook is read from the log). Nothing in it is ever
changed or removed.

A project made with an older tts-takes (`takes.json`, `picks.json`, `notes.json`, `hidden.json`, `messages.json`) is
turned into these files the first time it is opened; the old files are kept in `takes/.tts-takes/old/`.
`tts-takes migrate --check` says what would change, `tts-takes migrate [--all]` does it now, for one project or for
every project on the home page; it also writes tts-takes' parts of the line notes again, as today's tts-takes writes
them.

### A note in your notes vault

If you keep notes in Obsidian (or any folder of Markdown), tts-takes can keep a note about the project there. Name
the file in the config:

```toml
vault_note = "~/Documents/Notes/Projects/Starlight/Voice-over.md"
```

From then on, every change (a take made, a pick, a note, a notebook message, a script edit, an export) writes it
again: where the project's files are (script, takes, line notes, export), how many lines are picked, a table of every
line with its text, the pick, the picked file and your notes, what waits for Claude, and the latest changes. No audio
goes into the vault, only paths to it. Like the line notes, the note is yours too: tts-takes writes only between its
`<!-- tts-takes:summary -->` marks and its keys `picked` and `tts-takes`; the rest of the front matter (`status`,
`project`, `tags`, …) is written once and then left to you, and anything you add outside the marks stays. A vault
that cannot be written is reported and never stops the change itself. `tts-takes migrate` writes it at once.

### All your projects in one studio

One studio serves every project. Its home page, http://localhost:8765/ (`tts-takes listen` outside a project folder),
shows each one: how many lines are picked, lines whose text changed or that have no takes yet, notes waiting for
Claude, its latest notebook message, and whether takes are being made. Click one to open its page (`← Projects` goes
back). Running `tts-takes listen` in another project while the studio runs just opens that project in it.

A project is on the list once you use it (`init`, `generate`, `listen`, …), or add one from the home page, which
can also make a new one. The list is a small file you can edit, `~/.tts-takes/projects.toml`; `tts-takes projects`
shows it, `tts-takes projects add|remove PATH` changes it. Taking a project off the list never touches its files.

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

### Editing the script on the page

**Edit** (or `e`) on a line changes its text and its `max`; **+ Line** adds a line after it, and the editor can move a
line up or down or delete it. The page writes `script.txt` itself: comments and the other lines stay as you wrote
them. Before a line is added, moved or deleted, unnamed lines get their number written out (`[03] …`), so every take
stays with its line.

No take is lost. When a line's text changes, its takes are marked *old text*, and **New takes for this text** (`g`, or
`tts-takes generate` in the terminal) makes the config's takes again: the takes of the old text are kept as
`take~2`, `take~3`, … with their pick and note. A deleted line's takes stay in the takes folder and come back if a
line with the same id is added again. `tts-takes status` lists lines whose text changed, and `export` warns when a
picked take is of an older text.

If `script.txt` is made from another file (a film's script, say), put `edit_script = false` in the config: the page
then shows the script as read-only and says so.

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
| `kokoro` | `voice`, `speed`, `sentence_pause`, `clause_pause`, `lang` | 82 M parameters, fast even on a CPU, 54 voices in nine languages (the first letter of a voice is its language: `a` American, `b` British English, …). Voices can be blended: `voice = "am_onyx:0.7+am_adam:0.3"`. No seed: the same settings give the same reading every time, so there is no *Again*; vary the settings instead. Gives the timing of every sound, so it supports `emphasis` (below) and can read phonemes. |
| `chatterbox` | `ref`, `exaggeration`, `cfg`, `temperature`, `deepen`, seeds | 500 M parameters, English. More natural rhythm. Speaks in its built-in voice or in the voice of `ref`, a ~10 s clip. Uses CUDA or Apple `mps` when available. |

Other settings: `title`, `script`, `out` (folder for everything generated), `target_lufs` (default −18),
`edit_script` (default true; false when the script is written by something else), `lines` (folder for the line
notes, default `lines`), and
`[pronounce]`, plain replacements applied before speaking (`"300,000" = "three hundred thousand"`). Write numbers
out like that: engines guess at figures.

Tips that came from using this on real narration:

- Short sentences, one thought each, the important word last. A rewrite fixes more than any setting.
- Generate two or three lines in several voices first and choose a voice by ear before generating everything.
- Run one large model at a time: two Chatterbox processes can fill 16 GB of memory.
- Don't speed a take up to fit a slot; pick a shorter take or shorten the line.

## Tweaking a take

![The tweak panel: settings, text and emphasis of one take](docs/tweak.jpg)

Press **Tweak** on a take (or `t`). The side panel shows everything the take was made with: engine, voice or reference
clip, each setting as a slider with a line on what it does, the seed, and the text. Change anything and press **Make
take**: the new take appears next to the others as `TAKE~2`, `TAKE~3`, … with what changed written on its card. The
original stays, so you can compare them with the number keys.

**Emphasis.** No engine here can simply be told "stress this word". What you can do, from most to least predictable:

| | Kokoro | Chatterbox |
|---|---|---|
| Rewrite: the word last in its sentence, a shorter sentence | yes | yes |
| A comma or dash before the word (buttons on the panel) | yes | yes |
| **Raise the `[[marked]]` words** by 0–9 dB after generating | yes, exact: uses Kokoro's timing of every sound | – |
| **A beat of silence** (0–700 ms) right before them | yes, exact | – |
| Edit the **phonemes** (IPA): `ˈ` main stress, `ˌ` secondary, `ː` longer | yes; effects are real but hard to predict, so listen | – |
| CAPITALS, a higher `exaggeration`, another seed | – | yes, unpredictable |

In the config a take can carry emphasis for all its lines: `emphasis = { gain_db = 3, pause_ms = 150 }`.

## The notebook, with Claude Code

The page has a notebook (**Notebook** in the header, or `c` on a take): you write what you hear, about the whole
narration, a line or one take. Claude Code reads it when you tell it to, works on it, and answers there. It does not
watch the page by itself; you decide when it looks.

Connect a narration project once, from its folder:

```bash
tts-takes connect-claude      # writes .mcp.json next to tts-takes.toml
```

`.mcp.json` names the `tts-takes mcp` server with this machine's paths; Claude Code started in that folder asks once
whether to trust it. (Keep `.mcp.json` out of version control if the project is shared.) Then:

1. Run `tts-takes listen` and write in the notebook, for example *"03 rushes the end; calmer, and more weight on born."*
2. In Claude Code, in the same folder, say *"read my tts-takes notebook"* (the notebook's **Copy prompt for Claude
   Code** button copies such a sentence).
3. Claude reads the open messages and the takes' measurements (duration, loudness, pauses inside the line, rough pitch
   and its spread), makes new takes that each change one thing, and answers in the notebook. Its answer carries a
   button per new take: **▶** plays it, **A/B** plays the take it came from and then the new one, **Pick** picks it.
   New takes also appear on the line, marked *Claude*, with Claude's reason on the card.

![The notebook: your note, Claude's answer with buttons for its takes](docs/claude.jpg)

Claude cannot hear. It works from your words and from measurements, and says so; you stay the judge. It does not pick
takes unless you ask, and leaves takes you hid alone. Its tools: `overview`, `listening_notes`, `get_messages`, `reply`, `make_take`,
`pick`, `note`, `phonemize`, `engine_guide`; `overview` of one line includes its history. Any other MCP client can use the same server: `tts-takes mcp CONFIG`.

Prefer the command line? `claude mcp add tts-takes --scope project -- "$(which tts-takes)" mcp "$PWD/tts-takes.toml"`
does the same as `connect-claude`.

### Any agent, every project

`tts-takes mcp` without a config serves every project on your list, so you connect once for all of them:

```bash
claude mcp add --scope user tts-takes -- "$(which tts-takes)" mcp     # Claude Code
codex mcp add tts-takes -- "$(which tts-takes)" mcp                    # Codex CLI
```

For Antigravity, Cursor or any other MCP client, **Settings → Agents & MCP** has the MCP JSON with this machine's
paths. Every tool takes an optional `project` (its id, folder, config path or title). Without it, the server uses the
project in the current folder, or the only project on the list. The agent's name comes from the client (`claude`,
`codex`, `antigravity`, `gemini`, …) and is shown on everything it makes. Set `TTS_TAKES_AGENT` to name a client that
does not send its name.

More tools for working with you: `list_projects`, `list_notebooks`, `read_notebook`, `add_notebook_cell`,
`fork_notebook_output`, `add_region_note`, `add_critique` and `slice_audio`. `slice_audio` cuts a range, with a little
padding, into `<out>/.slices/`, which you can pass to a tool that can listen. The agent proposes and you decide:
agents fork new candidates and leave critiques, but they don't overwrite or pick takes unless you ask. Click the sparkles
beside a take to review suggestions and choose **Try fix** or **×**. **Copy brief** on a notebook cell or script line copies a summary to
paste into any agent. Changes an agent makes show up on the open page within a couple of seconds.

## The manifest

```json
{
 "generator": "tts-takes 0.3.0",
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
written already levelled and `gain` is 1. `text` is the line as written in the script, `[[marks]]` included. A take
made from changed text also has `spoken_text`, and `phonemes` and `emphasis` when it used them. A picked take of an
older text of the line has `old_text`, that text. A take's `note` is included when you wrote one.

## Adding an engine

```bash
tts-takes engines                 # what there is: added or not, running or not
tts-takes engine add kokoro       # from the catalog, or: tts-takes engine add path/to/my-engine/
tts-takes engine update kokoro    # newer description and adapter from the catalog, packages as it pins them
tts-takes engine remove kokoro    # its model files stay in ~/.tts-takes/models (Model Hub can delete them too)
```

`engine add` copies the engine's folder to `~/.tts-takes/engines/<name>/` (set `TTS_TAKES_HOME` to move it) and makes
its own Python environment there with [uv](https://docs.astral.sh/uv/), after showing what it installs and under which
licence. Model files are still downloaded only on first use, after asking. The folder's files are yours to edit;
`engine update` keeps your copies as `.bak` when the catalog has newer ones. To try a newer version of an engine's
packages or weights than the one tts-takes pins, change `packages` (or `revision`) in your copy's `engine.toml` and run
`engine update`.

An engine is a folder with two files:

- **`engine.toml`**, its description: its settings with defaults, how the page's sliders and Claude may change them,
  what it can do (seed, word timings, phonemes, a list of voices), the packages it needs and its model files (with
  sizes and SHA-256 sums, which tts-takes checks when it downloads them). The main tts-takes process reads only this,
  so it never imports an engine's code. See [`catalog/kokoro/engine.toml`](src/tts_takes/catalog/kokoro/engine.toml)
  for every field.
- **`adapter.py`**, a small class: `load()` once, then `synth(text, settings, seed, phonemes=None)` returns a mono
  float32 array and a sample rate (and, if the engine can, the timing of every phoneme, which turns on emphasis). See
  [`catalog/kokoro/adapter.py`](src/tts_takes/catalog/kokoro/adapter.py). It subclasses `tts_takes_engine.Engine` and
  gets the description as `self.spec`. It runs in the engine's own long-lived process and environment, which needs only
  the small [`tts-takes-engine`](engine/) package, not tts-takes itself. tts-takes talks to that process in JSON lines;
  the protocol is described in [`engine/src/tts_takes_engine/host.py`](engine/src/tts_takes_engine/host.py).

tts-takes finds an engine's description in `~/.tts-takes/engines/<name>/`, then in its own
[`catalog/`](src/tts_takes/catalog/). An engine named in a take as `engine = "mypackage.module:MyEngine"` without a
description still works: its class attributes (`settings`, `controls`, `deterministic`, `timed`, `phonemes`) are read
instead.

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
| Piper (`piper-tts`) | speech runtime | MIT up to 1.2 ([rhasspy/piper](https://github.com/rhasspy/piper)); GPL-3.0 from 1.3, which is developed in [OHF-Voice/piper1-gpl](https://github.com/OHF-Voice/piper1-gpl). The catalog asks for `piper-tts>=1.2.0`, so a new install gets the GPL-3.0 release. | [PyPI piper-tts](https://pypi.org/project/piper-tts/) |
| Piper voices (`tr_TR-dfki-medium`, `en_US-lessac-medium`, …) | model files, ~63 MB each | Each voice has its own licence, given in the `MODEL_CARD` next to it. Check it before commercial use. | [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices) |
| Qwen3-TTS (MLX conversions) | speech model, ~1.3 GB at 4-bit | Apache 2.0 | [mlx-community](https://huggingface.co/mlx-community), from [QwenLM/Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) |
| `mlx-audio` | runtime for the above (Apple Silicon) | MIT | [Blaizzy/mlx-audio](https://github.com/Blaizzy/mlx-audio) |

Worth knowing before you ship a product built on these environments (not this tool):

- Kokoro reads text through **eSpeak NG** (bundled as a shared library in the `espeakng-loader` wheel) and
  **phonemizer**; both are **GPL-3.0-or-later**.
- Chatterbox's dependencies include **pykakasi** (GPL-3.0-or-later) and **soxr** (LGPL-2.1-or-later); the rest of its
  large dependency tree (PyTorch, transformers, …) is under permissive licences.
- The audio you generate is yours to use under the model licences above; the watermark stays in Chatterbox's output.

Licences were checked in December 2026. Check again if you depend on them.

## Status

We tested Studio with Kokoro on macOS (Apple Silicon) and Linux (ARM64 and emulated x86-64 in Docker).
The Qwen3 MLX adapter requires Apple Silicon. Open folder uses Finder on macOS and `xdg-open` or `gio` on Linux desktops.
Issues and engine adapters are welcome.
