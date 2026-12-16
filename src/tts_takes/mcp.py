"""An MCP server (stdio) that lets any MCP client (Claude Code, Codex CLI, Gemini CLI, Antigravity, Cursor, ...) work
with you on your tts-takes projects: read the lines, takes, Audio Notebooks and their measurements, read your notes
and messages with their timestamps, cut short slices of audio to pass to an audio-capable model, leave timed notes and
structured critiques, make new candidate takes and notebook forks, and answer you in the studio. The agent proposes;
you decide (it never picks or overwrites unless you ask).

    tts-takes mcp                   every project on your list (~/.tts-takes/projects.toml); tools take `project`
    tts-takes mcp PROJECT.toml      the same, with that project as the default

    claude mcp add --scope user tts-takes -- /path/to/tts-takes mcp
    codex mcp add tts-takes -- /path/to/tts-takes mcp

Whatever an agent writes is signed with its name, taken from the client's `clientInfo.name` at `initialize`
(normalized: "claude", "codex", "gemini", "antigravity", "cursor", ...), else TTS_TAKES_AGENT, else "agent".

No MCP library is needed: this speaks JSON-RPC 2.0 over stdin/stdout directly. Nothing may print to stdout except
protocol messages, so engines run with their output captured.
"""

import json
import os
import re
import sys
import traceback

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from . import __version__, messages, notebooks, projects, secrets, slicing, specs
from .generate import ensure_measured, make_variant, phonemize, variant_info
from .project import Project
from .specs import find, known

INSTRUCTIONS = """tts-takes: narration and voice experiments made with text-to-speech, several takes per line, picked by ear by
the person you are working with in the tts-takes studio (usually http://localhost:8765). You propose; they decide.

Projects: this server reaches every project on the person's list. Start with list_projects and pass `project` (its
id, folder or title) to the other tools. Without `project` the default is used: the config the server was started
with, else tts-takes.toml in the current folder, else the only project on the list.

Feedback: listening_notes returns what the person (and other agents) said about specific audio: whole-take notes,
timed region notes (start_s/end_s in seconds) and critiques, with abs_path to each WAV and its measurements; filter
with `notebook` or `line`. get_messages: requests written to you in the studio. overview: the script's lines and takes.

You cannot hear the audio. Measurements (duration, loudness, pauses, rough median pitch and pitch spread in
semitones) are hints, not listening. To examine a moment, slice_audio cuts a short WAV around it (pad_s of context;
focus_start_s/focus_end_s say where the range sits inside the slice) that you can pass to an audio-capable model or
tool if you have one. Say plainly what you could and could not check, and ask the person to listen.

Audio Notebooks are where voices are explored: list_notebooks, then read_notebook (cells with their text and model
targets; outputs with settings, measurements, notes, region notes and critiques). To propose a change, use
fork_notebook_output with only what you change and a one-line `why`; to try a new text or engine matrix, use
add_notebook_cell (run=true synthesizes it now). For script lines, make_take from an existing take.

What you leave: add_region_note marks a moment (start_s/end_s) with a short note; add_critique records a structured
proposal (summary, optional range, suggested_settings / suggested_text / suggested_engine) that the person can apply
or dismiss in the studio with one click. Everything you write carries your name.

Agent proposes, human decides: never pick a take unless the person explicitly asks; never overwrite or delete the
person's notes (you can change only your own region notes); never change the script file unless asked. Make new
candidates (forks, takes) next to theirs instead. Takes and outputs marked hidden were rejected: do not build on them
unless asked. Typical loop: get_messages / listening_notes -> read_notebook or overview -> slice_audio where useful ->
a few forks or takes that each change one thing -> add_critique, or reply (line, takes=[the new takes],
answers=[the message ids]) saying in one or two sentences what each changed. Keep replies short.

What tends to work: shorter sentences with the important word last; a comma or dash before a word to set it apart.
Chatterbox: lower cfg = slower and more deliberate (0.25 for calm documentary narration), exaggeration 0.3-0.5 calm,
higher is livelier and faster; a new seed gives a different performance. Kokoro: speed, sentence_pause and clause_pause
are exact; voices can be blended ("am_onyx:0.7+am_adam:0.3"); it has no seed. With Kokoro, emphasis.gain_db (0-9) and
emphasis.pause_ms (0-700) act exactly on the [[marked]] words of the text, and phonemes (IPA, see phonemize) can move
stress: ˈ main stress before a syllable, ˌ secondary, ː longer sound. Change the text of a take, not the script file,
unless the person asks for the script to change. engine_guide lists every engine's settings.

Cloud engines send the text to a cloud API and run only after the person has given consent in Model Hub; if a tool
says consent is missing, ask the person and do not switch engines to get around it. Never use a recording of a real
person as a reference clip without that person's consent. Chatterbox output carries an AI watermark; there is no way
to turn it off here, and you should not look for one."""

STR = {'type': 'string'}
NUM = {'type': 'number'}
PROJECT = {
    'type': 'string',
    'description': "project id, folder, config path or title (see list_projects); default: the server's project",
}
AGENT = {'type': 'string', 'description': 'your name as the author of what you write (default: your MCP client name)'}
TARGET = {
    'type': 'object',
    'description': 'what audio: {"notebook", "cell", "output"} for a notebook output, or {"line", "take"} for a script take',
    'properties': {'notebook': STR, 'cell': STR, 'output': STR, 'line': STR, 'take': STR, 'variant': STR},
}
TARGET_PROPS = {
    'type': 'array',
    'description': 'model targets: [{"engine", "settings"?, "label"?, "seed"?}] (default: the first Voice Cast profiles)',
    'items': {
        'type': 'object',
        'properties': {'engine': STR, 'settings': {'type': 'object'}, 'label': STR, 'seed': {'type': 'integer'}},
        'required': ['engine'],
    },
}
EMPHASIS = {
    'type': 'object',
    'properties': {'gain_db': NUM, 'pause_ms': NUM},
    'description': 'Kokoro only: raise the [[marked]] words / put silence before them',
}


def _tool(name, description, props=None, required=(), project=True):
    props = dict(props or {})
    if project:
        props['project'] = PROJECT
    return {
        'name': name,
        'description': description,
        'inputSchema': {'type': 'object', 'properties': props, 'required': list(required)},
    }


TOOLS = [
    _tool(
        'list_projects',
        "The projects on the person's list: id, title, folder, lines and picks, notebooks, how many takes or outputs "
        'carry feedback (listening_notes), open messages and when each last changed. Pass an id as `project` elsewhere.',
        project=False,
    ),
    _tool(
        'overview',
        'Every line of the script with its takes: settings, who made them, duration, loudness, pauses, '
        'pitch, which one is picked, notes, and open messages. Give `line` to see only one line in full detail.',
        {'line': {**STR, 'description': 'a line id, e.g. "03"'}},
    ),
    _tool(
        'listening_notes',
        'Whole-take notes, timed region notes and critiques on script takes and Audio Notebook outputs, with the audio '
        'path (file relative to audio_root, and abs_path), duration, loudness, pauses, settings and author. start_s and '
        'end_s are seconds. Filter with `notebook` (an id) or `line`; include_hidden=false leaves out rejected ones.',
        {'notebook': STR, 'line': STR, 'include_hidden': {'type': 'boolean'}},
    ),
    _tool(
        'get_messages',
        'Messages the person wrote to you in the studio (open ones unless include_done).',
        {'include_done': {'type': 'boolean'}},
    ),
    _tool(
        'reply',
        "Write a message in the studio. `answers`: ids of the person's messages this answers "
        '(they are marked answered). `takes`: names of takes of `line` you want listened to; the studio shows them as '
        'buttons that play each one or compare it with the take it came from.',
        {
            'text': STR,
            'line': STR,
            'variant': STR,
            'answers': {'type': 'array', 'items': {'type': 'integer'}},
            'takes': {'type': 'array', 'items': STR},
            'agent': AGENT,
        },
        ['text'],
    ),
    _tool(
        'make_take',
        'Make a new take of one script line starting from an existing take (`base`) with some things changed. '
        'Blocks until it is made (Kokoro ~1-3 s, Chatterbox ~10-30 s incl. loading) and returns its measurements next '
        "to the base's. Only what you pass changes; with nothing changed it is a new seed (engines with a seed only). "
        "Cloud engines need the person's consent.",
        {
            'line': STR,
            'base': {**STR, 'description': 'take or variant name, e.g. "cb-onyx-s7" or "kokoro-adam~3"'},
            'settings': {'type': 'object', 'description': 'engine settings to change, see engine_guide'},
            'engine': {**STR, 'description': 'switch engine (settings then start from its defaults)'},
            'text': {**STR, 'description': 'what to say instead of the script line; [[word]] marks emphasis'},
            'phonemes': {**STR, 'description': 'Kokoro only: IPA to read instead of the text'},
            'emphasis': EMPHASIS,
            'seed': {'type': 'integer'},
            'why': {**STR, 'description': 'one short phrase shown in the studio, e.g. "slower, stress on born"'},
            'agent': AGENT,
        },
        ['line', 'base'],
    ),
    _tool(
        'pick',
        'Choose the take of a line that goes into the export. Only when the person explicitly asked you to.',
        {'line': STR, 'variant': STR, 'agent': AGENT},
        ['line', 'variant'],
    ),
    _tool(
        'note',
        'Write the whole-take note of a script take (replaces the note; empty text removes it). Only when the person '
        'asked; for your own feedback use add_region_note or add_critique.',
        {'line': STR, 'variant': STR, 'text': STR, 'agent': AGENT},
        ['line', 'variant', 'text'],
    ),
    _tool(
        'phonemize',
        'The phonemes (IPA) Kokoro would read for a text, to edit and pass to make_take or fork_notebook_output.',
        {'text': STR, 'voice': STR},
        ['text'],
    ),
    _tool('engine_guide', 'The settings of each engine with their ranges and what they do.'),
    _tool(
        'list_notebooks',
        "The project's Audio Notebooks: id, title, how many cells and audio outputs, how many notes "
        '(whole-take notes, region notes and open critiques) their outputs carry, and when each last changed.',
    ),
    _tool(
        'read_notebook',
        'One Audio Notebook: its cells in order (markdown notes; synth cells with text, max seconds and model '
        'targets) and every audio output with engine, settings, seed, text, file/abs_path (audio_root is the output '
        'folder), duration, loudness, pauses, pitch, parent output, author (`by`) and rationale (`origin`), star, '
        'hidden, note, region notes and critiques. Give `cell` for one cell only.',
        {'notebook': STR, 'cell': STR},
        ['notebook'],
    ),
    _tool(
        'add_notebook_cell',
        'Propose a new cell in an Audio Notebook: kind "synth" (text, max seconds, model targets) or "markdown" '
        "(markdown). run=true synthesizes a synth cell now (blocks; cloud engines need the person's consent) and "
        'returns its outputs. after_id puts it after that cell (default: at the end).',
        {
            'notebook': STR,
            'kind': {'type': 'string', 'enum': ['synth', 'markdown']},
            'title': STR,
            'text': {**STR, 'description': 'what to say; [[word]] marks emphasis'},
            'markdown': STR,
            'max': {**NUM, 'description': 'most seconds the line may take'},
            'targets': TARGET_PROPS,
            'after_id': STR,
            'run': {'type': 'boolean'},
            'agent': AGENT,
        },
        ['notebook'],
    ),
    _tool(
        'fork_notebook_output',
        'Make a candidate next to a notebook output with some things changed (only what you pass changes; the '
        "original stays). Blocks until it is made and returns its measurements next to the base's. `why`: one line "
        "shown in the studio as your rationale. Cloud engines need the person's consent.",
        {
            'notebook': STR,
            'cell': STR,
            'output': STR,
            'settings': {'type': 'object', 'description': 'engine settings to change, see engine_guide'},
            'engine': {**STR, 'description': 'switch engine (settings then start from its defaults)'},
            'text': {**STR, 'description': 'what to say instead; [[word]] marks emphasis'},
            'phonemes': {**STR, 'description': 'Kokoro only: IPA to read instead of the text'},
            'emphasis': EMPHASIS,
            'seed': {'type': 'integer'},
            'label': STR,
            'why': {**STR, 'description': 'one line, e.g. "slower, softer on sun"'},
            'note': {**STR, 'description': 'a note on the new output'},
            'agent': AGENT,
        },
        ['notebook', 'cell', 'output'],
    ),
    _tool(
        'add_region_note',
        'Mark a moment of a take or notebook output (start_s to end_s, at least 0.05 s) with a short note, signed '
        "with your name. With `id` you change (or with delete=true remove) one of your own notes; the person's notes "
        'are theirs. kind: "note" (default) or "critique".',
        {
            'target': TARGET,
            'start_s': NUM,
            'end_s': NUM,
            'text': STR,
            'id': STR,
            'delete': {'type': 'boolean'},
            'kind': {'type': 'string', 'enum': ['note', 'critique']},
            'agent': AGENT,
        },
        ['target'],
    ),
    _tool(
        'add_critique',
        'Leave a structured critique on a take or notebook output: a summary of what to fix, optionally the range it '
        'is about (start_s and end_s, both or neither) and what to try (suggested_settings, suggested_text, '
        'suggested_engine). The person applies or dismisses it in the studio; it starts "open".',
        {
            'target': TARGET,
            'summary': STR,
            'start_s': NUM,
            'end_s': NUM,
            'suggested_settings': {'type': 'object'},
            'suggested_text': STR,
            'suggested_engine': STR,
            'agent': AGENT,
        },
        ['target', 'summary'],
    ),
    _tool(
        'slice_audio',
        'Cut start_s..end_s of a take or notebook output (with pad_s seconds of context each side, default 0.3, '
        'at most 5) into a WAV under <audio_root>/.slices/ that you can pass to an audio-capable model or tool. '
        'Returns its path, where the slice sits in the original (clip_start_s/clip_end_s), where the range sits '
        'inside the slice (focus_start_s/focus_end_s), the text, and the region notes that overlap it.',
        {'target': TARGET, 'start_s': NUM, 'end_s': NUM, 'pad_s': NUM},
        ['target', 'start_s', 'end_s'],
    ),
]
TOOL_NAMES = [t['name'] for t in TOOLS]

#: what the studio's agent card lists (name, one line)
TOOL_SUMMARIES = [
    ('list_projects', 'See every project on your list and pass its id as `project`'),
    ('listening_notes', 'Read your whole-take and timed notes with timestamps and audio paths'),
    ('get_messages', 'Read the requests you wrote in the studio'),
    ('overview', 'Read the script lines, their takes and measurements'),
    ('list_notebooks', 'List the Audio Notebooks of a project'),
    ('read_notebook', 'Read a notebook: cells, targets, outputs, notes and critiques'),
    ('slice_audio', 'Cut the moment a note is about into a short WAV for an audio-capable model'),
    ('add_region_note', "Leave a timed note on a take or output, signed with the agent's name"),
    ('add_critique', 'Leave a structured critique you can apply or dismiss with one click'),
    ('fork_notebook_output', 'Propose a candidate next to a notebook output, with a one-line rationale'),
    ('add_notebook_cell', 'Propose a new notebook cell (and run it)'),
    ('make_take', 'Make a new candidate take of a script line from an existing take'),
    ('reply', 'Answer your messages in the studio'),
]

# --- who is writing -------------------------------------------------------------------------------------------------
_KNOWN_AGENTS = (('claude', 'claude'), ('openai-codex', 'codex'), ('codex', 'codex'), ('antigravity', 'antigravity'))
_KNOWN_AGENTS += (('gemini', 'gemini'), ('cursor', 'cursor'))
#: authors that mean the person or tts-takes itself; an agent never writes as one of them
RESERVED_AUTHORS = ('you', 'config', 'notebook', 'studio', 'tts-takes', 'page')


def agent_slug(name):
    """A short, stable author name for an MCP client: "Claude Code" -> claude, "codex-mcp-client" -> codex,
    "gemini-cli" -> gemini, "Antigravity" -> antigravity, "Cursor" -> cursor, anything else lowercased with dashes
    (at most 24 characters); "agent" when empty. Never one of the names that mean the person (RESERVED_AUTHORS)."""
    s = re.sub(r'[^a-z0-9]+', '-', str(name or '').strip().lower()).strip('-')
    if not s:
        return 'agent'
    for prefix, slug in _KNOWN_AGENTS:
        if s.startswith(prefix):
            return slug
    s = s[:24].strip('-') or 'agent'
    return f'agent-{s}' if s in RESERVED_AUTHORS else s


# --- which project --------------------------------------------------------------------------------------------------
def _listed():
    try:
        return projects.load()
    except SystemExit:  # a broken projects.toml: paths still work
        return []


def _peek(config):
    """(title, error) of a listed project, read from its toml alone."""
    folder = os.path.basename(os.path.dirname(config))
    try:
        with open(config, 'rb') as f:
            cfg = tomllib.load(f)
    except FileNotFoundError:
        return folder, 'not found: moved or deleted?'
    except (OSError, ValueError) as e:
        return folder, str(e)[:200]
    return str(cfg.get('title') or folder), None


def _available(configs):
    if not configs:
        return (
            f'No projects are on the list yet ({projects.list_file()}): open one in the studio, or pass `project` '
            'as a project folder or its tts-takes.toml.'
        )
    rows = []
    for c in configs:
        title, err = _peek(c)
        rows.append(f'{projects.pid(c)} "{title}" ({os.path.dirname(c)})' + (f' [broken: {err}]' if err else ''))
    return 'Available projects: ' + '; '.join(rows) + '. Pass `project` (an id from list_projects).'


def _find_config(arg):
    configs = _listed()
    for c in configs:
        if projects.pid(c) == arg:
            return c
    path = os.path.abspath(os.path.expanduser(arg))
    if os.path.exists(path):
        try:
            return projects.config_of(path)
        except SystemExit:
            pass
    want = arg.strip().casefold()
    matches = [c for c in configs if _peek(c)[0].strip().casefold() == want]
    if len(matches) == 1:
        return matches[0]
    if matches:
        ids = ', '.join(f'{projects.pid(c)} ({os.path.dirname(c)})' for c in matches)
        raise SystemExit(f'More than one project is called "{arg}": {ids}. Pass its id as `project`.')
    raise SystemExit(f'No project "{arg}". ' + _available(configs))


def _resolve_project(default_config=None, arg_project=None):
    """The project a tool call is about: `project` given (an id, a folder or config path, or a title), else the
    server's default config, else tts-takes.toml in the current folder, else the only project on the list."""
    if arg_project not in (None, ''):
        if not isinstance(arg_project, str):
            raise SystemExit('`project` must be a project id, folder, config path or title (see list_projects)')
        return Project(_find_config(arg_project))
    if default_config:
        if not os.path.isfile(default_config):
            raise SystemExit(f'no config at {default_config}')
        return Project(default_config)
    here = os.path.join(os.getcwd(), 'tts-takes.toml')
    if os.path.isfile(here):
        return Project(here)
    configs = _listed()
    valid = [c for c in configs if _peek(c)[1] is None]
    if len(valid) == 1:
        return Project(valid[0])
    raise SystemExit('Which project? ' + _available(configs))


def _project_ref(project):
    return {'id': projects.pid(project.config_path), 'title': project.cfg.get('title') or os.path.basename(project.root)}


# --- small helpers --------------------------------------------------------------------------------------------------
SAFE = re.compile(r'[A-Za-z0-9_.~-]+')


def _quiet(*a, **k):
    """Engine progress has nowhere to go here (stdout is the protocol); errors come back as exceptions."""


def _req(a, key):
    v = a.get(key)
    if not isinstance(v, str) or not v.strip():
        raise SystemExit(f'give `{key}`')
    return v.strip()


def _safe(value, what):
    if not isinstance(value, str) or not SAFE.fullmatch(value) or value in ('.', '..'):
        raise SystemExit(f'invalid {what} "{value}"')
    return value


def _num(v, what):
    if v is None:
        return None
    if isinstance(v, bool):
        raise SystemExit(f'{what} must be a number of seconds')
    if isinstance(v, (int, float)):
        return v
    try:
        return float(v)
    except (TypeError, ValueError):
        raise SystemExit(f'{what} must be a number of seconds')


def _object(v, what):
    if v is not None and not isinstance(v, dict):
        raise SystemExit(f'{what} must be an object')
    return v


def _consent(project, engines):
    problem = secrets.missing_cloud_consent(engines, project)
    if problem:
        raise SystemExit(problem + ' Ask the person to allow it in the studio; do not switch engines to get around it.')


def _target(a):
    """('notebook', nid, cid, oid) or ('take', line, take) from a tool's `target` (or its own arguments)."""
    t = a.get('target')
    if t is None:
        t = a
    if not isinstance(t, dict):
        raise SystemExit('`target` must be {"notebook", "cell", "output"} or {"line", "take"}')
    if any(t.get(k) for k in ('notebook', 'cell', 'output')):
        nid, cid, oid = (t.get(k) for k in ('notebook', 'cell', 'output'))
        if not all(isinstance(x, str) and x for x in (nid, cid, oid)):
            raise SystemExit('a notebook target needs "notebook", "cell" and "output"')
        return 'notebook', nid, cid, oid
    line, take = t.get('line'), t.get('take') or t.get('variant')
    if not line or not take:
        raise SystemExit('`target` must be {"notebook", "cell", "output"} or {"line", "take"}')
    return 'take', _safe(line, 'line'), _safe(take, 'take')


def _output(project, nid, cid, oid):
    nb = notebooks.get_notebook(project, nid)
    _, cell = notebooks._find_cell(nb, cid)
    return cell, notebooks._find_output(cell, oid)


def _take(project, line, take):
    rec = project.store.take(line, take)
    if rec is None:
        raise SystemExit(f'Take not found: line "{line}" has no take "{take}".')
    return rec


OUTPUT_KEYS = (
    'id', 'label', 'engine', 'provider_type', 'file', 'abs_path', 'settings', 'seed', 'text', 'source_text', 'dur', 'lufs',
    'peak_db', 'pauses', 'pitch_hz', 'pitch_range_st', 'parent', 'by', 'origin', 'starred', 'hidden', 'note', 'regions',
    'critiques', 'promoted_line',
)  # fmt: skip


def _critiques(rec):
    return [c for c in rec.get('critiques') or [] if isinstance(c, dict)]


def _output_view(project, o):
    """A notebook output for an agent: everything but the waveform outline."""
    v = {k: o.get(k) for k in OUTPUT_KEYS}
    v.update(
        abs_path=project.file(o['file']) if o.get('file') else None,
        starred=bool(o.get('starred')),
        hidden=bool(o.get('hidden')),
        note=o.get('note') or '',
        regions=o.get('regions') or [],
        critiques=_critiques(o),
    )
    return v


def _cell_view(project, cell):
    v = {k: x for k, x in cell.items() if k != 'outputs'}
    if cell.get('kind') == 'synth' or 'outputs' in cell:
        v['outputs'] = [_output_view(project, o) for o in cell.get('outputs') or []]
    return v


# --- what the tools read --------------------------------------------------------------------------------------------
def _summary(project, line, picks, notes, detail=False):
    files = project.store.takes_of(line['id'])
    hidden = set(project.store.hidden().get(line['id'], []))
    takes = []
    for v, f in files.items():
        try:
            inf = variant_info(project, line['id'], v)
        except SystemExit:
            continue
        d = {
            'take': v,
            'engine': inf['engine'],
            'dur': f['dur'],
            'lufs': f['lufs'],
            'pitch_hz': f.get('pitch_hz'),
            'pitch_range_st': f.get('pitch_range_st'),
            'pauses': f.get('pauses'),
            'by': f.get('by', 'config'),
        }
        defaults = find(inf['engine'], project=project).defaults
        d['settings'] = (
            inf['settings']
            if detail
            else {k: x for k, x in inf['settings'].items() if x != defaults.get(k) or k in ('voice', 'ref')}
        )
        if not find(inf['engine'], project=project).deterministic:
            d['seed'] = inf['seed']
        for k in ('source_text', 'phonemes'):
            if inf.get(k) and (k != 'source_text' or inf[k] != line['text']):
                d['text' if k == 'source_text' else k] = inf[k]
        if inf['emphasis']:
            d['emphasis'] = inf['emphasis']
        if f.get('origin'):
            d['why'] = f['origin']
        if notes.get(f'{line["id"]}/{v}'):
            d['note'] = notes[f'{line["id"]}/{v}']
        if f.get('regions'):
            d['regions'] = f['regions']
        if _critiques(f):
            d['critiques'] = _critiques(f)
        if line.get('max') and f['dur'] > line['max']:
            d['over_max'] = True
        if v in hidden:
            d['hidden_by_person'] = True
        if f.get('parent'):
            d['made_from'] = f['parent']
        takes.append(d)
    out = {'id': line['id'], 'text': line['text'], 'pick': picks.get(line['id']), 'takes': takes}
    if line.get('max'):
        out['max_s'] = line['max']
    if detail:  # what happened to the line: who made, picked, noted or changed what (from the project's log)
        from .store import _event

        out['history'] = [f'{e["time"][:16].replace("T", " ")} {_event(e)}' for e in project.store.history(line['id'])[-25:]]
    return out


def _listening_notes(project, notebook=None, line=None, include_hidden=True):
    """Every take and notebook output with a whole-take note, region notes or open critiques."""
    result = []

    def append(rec, note, hidden, **location):
        crits = _critiques(rec)
        if not (note or rec.get('regions') or any(c.get('status', 'open') == 'open' for c in crits)):
            return
        if hidden and not include_hidden:
            return
        file = rec.get('file')
        result.append(
            {
                **location,
                'file': file,
                'abs_path': project.file(file) if file else None,
                'engine': rec.get('engine'),
                'text': rec.get('source_text') or rec.get('text'),
                'note': note,
                'regions': rec.get('regions', []),
                'hidden_by_person': hidden,
                'dur': rec.get('dur'),
                'lufs': rec.get('lufs'),
                'pauses': rec.get('pauses'),
                'settings': rec.get('settings'),
                'by': rec.get('by'),
                'critiques': crits,
            }
        )

    if line is not None or notebook is None:
        notes, hidden = project.store.notes(), project.store.hidden()
        takes = {line: project.store.takes_of(_safe(line, 'line'))} if line is not None else project.store.takes()
        for lid, recs in takes.items():
            for name, rec in recs.items():
                append(rec, notes.get(f'{lid}/{name}', ''), name in hidden.get(lid, []), line=lid, take=name)
    if notebook is not None or line is None:
        ids = [notebook] if notebook is not None else [info['id'] for info in notebooks.list_notebooks(project)]
        for nid in ids:
            nb = notebooks.get_notebook(project, nid)
            for cell in nb.get('cells') or []:
                for rec in cell.get('outputs') or []:
                    append(
                        rec,
                        rec.get('note', ''),
                        bool(rec.get('hidden')),
                        notebook=nid,
                        cell=cell['id'],
                        output=rec['id'],
                        label=rec.get('label'),
                        starred=bool(rec.get('starred')),
                    )
    return {'audio_root': project.out, 'takes': result}


def _list_projects():
    out = []
    for c in _listed():
        s = projects.summary(c)
        entry = {'id': s['id'], 'title': s.get('title') or _peek(c)[0], 'folder': os.path.dirname(c), 'config': c}
        if s.get('error'):
            out.append({**entry, 'error': s['error']})
            continue
        try:
            p = Project(c)
            nbs = notebooks.list_notebooks(p)
            feedback = len(_listening_notes(p)['takes'])
        except (SystemExit, Exception) as e:  # a project that breaks here must not hide the others
            out.append({**entry, 'error': str(e)[:300]})
            continue
        entry.update(
            lines=s['lines'],
            picked=s['picked'],
            notebooks=len(nbs),
            listening_notes=feedback,
            open_messages=s['waiting_for_claude'],
            updated_text=s['updated_text'],
        )
        out.append(entry)
    return {'projects': out}


def _notes_count(nb):
    n = 0
    for cell in nb.get('cells') or []:
        for o in cell.get('outputs') or []:
            n += bool(o.get('note')) + len(o.get('regions') or [])
            n += sum(1 for c in _critiques(o) if c.get('status', 'open') == 'open')
    return n


def _clean_targets(project, targets):
    if not isinstance(targets, list):
        raise SystemExit('targets must be a list of {"engine", "settings"?, "label"?, "seed"?}')
    out = []
    for t in targets:
        if not isinstance(t, dict) or not isinstance(t.get('engine'), str) or not t['engine']:
            raise SystemExit('every target needs an "engine" (see engine_guide)')
        spec = find(t['engine'], project=project)
        settings = _object(t.get('settings'), "a target's settings") or {}
        unknown = set(settings) - set(spec.defaults)
        if unknown:
            raise SystemExit(f'{spec.name} has no setting {", ".join(sorted(unknown))} (it has: {", ".join(spec.defaults)})')
        clean = {
            'id': t.get('id') if isinstance(t.get('id'), str) and t.get('id') else notebooks._uid('t'),
            'label': t.get('label') or spec.name,
            'engine': spec.name,
            'settings': {**spec.defaults, **settings},
            'seed': t.get('seed') if isinstance(t.get('seed'), int) and not isinstance(t.get('seed'), bool) else 7,
        }
        for k in ('emphasis', 'phonemes'):
            if t.get(k) is not None:
                clean[k] = t[k]
        out.append(clean)
    return out


# --- the tools ------------------------------------------------------------------------------------------------------
def _t_overview(project, a, agent):
    picks, notes = project.store.picks(), project.store.notes()
    ensure_measured(project)
    lines = [project.line(a['line'])] if a.get('line') else project.lines
    return {
        'project': _project_ref(project),
        'title': project.cfg.get('title'),
        'target_lufs': project.target_lufs,
        'lines': [_summary(project, l, picks, notes, detail=bool(a.get('line'))) for l in lines],
        'open_messages': messages.open_messages(project),
        'note': 'pauses = [start_s, length_s] of silences inside the take; pitch is rough (autocorrelation).',
    }


def _t_listening_notes(project, a, agent):
    include_hidden = a.get('include_hidden')
    return _listening_notes(
        project, a.get('notebook') or None, a.get('line') or None, True if include_hidden is None else bool(include_hidden)
    )


def _t_get_messages(project, a, agent):
    return messages.all_messages(project) if a.get('include_done') else messages.open_messages(project)


def _t_reply(project, a, agent):
    if a.get('takes'):
        if not a.get('line'):
            raise SystemExit('give `line` when naming takes')
        have = project.store.takes_of(a['line'])
        missing = [t for t in a['takes'] if t not in have]
        if missing:
            raise SystemExit(f'line {a["line"]} has no take {", ".join(missing)}')
    mid = messages.add(
        project, agent, _req(a, 'text'), a.get('line'), a.get('variant'), set(a.get('answers') or []), a.get('takes')
    )
    return {'ok': True, 'id': mid}


def _t_make_take(project, a, agent):
    line, base = _req(a, 'line'), _req(a, 'base')
    picks, notes = project.store.picks(), project.store.notes()
    _consent(project, [a.get('engine') or variant_info(project, line, base)['engine']])
    v = make_variant(
        project,
        line,
        base,
        settings=_object(a.get('settings'), 'settings'),
        text=a.get('text'),
        phonemes=a.get('phonemes'),
        emphasis=_object(a.get('emphasis'), 'emphasis'),
        seed=a.get('seed'),
        engine=a.get('engine'),
        by=agent,
        note=a.get('why', ''),
        log=_quiet,
    )
    s = _summary(project, project.line(line), picks, notes)
    return {
        'made': v,
        'new': next(t for t in s['takes'] if t['take'] == v),
        'base': next((t for t in s['takes'] if t['take'] == base), None),
    }


def _t_pick(project, a, agent):
    line = _req(a, 'line')
    project.line(line)
    project.store.pick(line, a.get('variant') or a.get('take'), who=agent)
    return {'ok': True}


def _t_note(project, a, agent):
    project.store.note(_req(a, 'line'), a.get('variant') or a.get('take'), a.get('text') or '', who=agent)
    return {'ok': True}


def _t_phonemize(project, a, agent):
    settings = {**find('kokoro').defaults, **({'voice': a['voice']} if a.get('voice') else {})}
    return {'phonemes': phonemize(project, 'kokoro', settings, _req(a, 'text'))}


def _t_engine_guide(project, a, agent):
    return {
        n: {
            'about': find(n).about,
            'defaults': find(n).defaults,
            'controls': find(n).controls,
            'has_seed': not find(n).deterministic,
            'word_timings_for_emphasis': find(n).timed,
            'reads_phonemes': find(n).phonemes,
            'provider_type': find(n).provider_type,
        }
        for n in known()
    }


def _t_list_notebooks(project, a, agent):
    out = []
    for info in notebooks.list_notebooks(project):
        try:
            count = _notes_count(notebooks.get_notebook(project, info['id']))
        except (SystemExit, OSError, ValueError):
            count = 0
        out.append(
            {k: info.get(k) for k in ('id', 'title', 'cell_count', 'output_count')}
            | {'notes_count': count, 'updated': info.get('updated')}
        )
    return {'project': _project_ref(project), 'notebooks': out}


def _t_read_notebook(project, a, agent):
    nid = _req(a, 'notebook')
    nb = notebooks.get_notebook(project, nid)
    cells = nb.get('cells') or []
    if a.get('cell'):
        _, cell = notebooks._find_cell(nb, a['cell'])
        cells = [cell]
    return {
        'project': _project_ref(project),
        'id': nb.get('id') or nid,
        'title': nb.get('title'),
        'created': nb.get('created'),
        'updated': nb.get('updated'),
        'audio_root': project.out,
        'cells': [_cell_view(project, c) for c in cells],
    }


def _t_add_notebook_cell(project, a, agent):
    nid = _req(a, 'notebook')
    kind = a.get('kind') or 'synth'
    if kind not in ('synth', 'markdown'):
        raise SystemExit('kind is "synth" or "markdown"')
    notebooks.get_notebook(project, nid)
    data = {}
    for k in ('title', 'text', 'markdown'):
        if a.get(k) is not None:
            if not isinstance(a[k], str):
                raise SystemExit(f'{k} must be text')
            data[k] = a[k]
    if a.get('max') is not None:
        mx = _num(a['max'], 'max')
        if not mx or mx <= 0:
            raise SystemExit('max must be a positive number of seconds')
        data['max'] = mx
    run = bool(a.get('run')) and kind == 'synth'
    if kind == 'synth':
        data['targets'] = (
            _clean_targets(project, a['targets']) if a.get('targets') is not None else notebooks._default_targets(project)
        )
    if run:
        if not (data.get('text') or '').strip():
            raise SystemExit('give `text` to run the cell')
        if not data['targets']:
            raise SystemExit('give `targets` (the project has no Voice Cast to start from)')
        _consent(project, [t['engine'] for t in data['targets']])
    cell = notebooks.add_cell(project, nid, kind=kind, after_id=a.get('after_id') or None, data=data, by=agent)
    outputs = []
    if run:
        outputs = notebooks.run_cell(project, nid, cell['id'], log=_quiet, by=agent)
        _, cell = notebooks._find_cell(notebooks.get_notebook(project, nid), cell['id'])
    return {'notebook': nid, 'cell': _cell_view(project, cell), 'outputs': [_output_view(project, o) for o in outputs]}


def _t_fork_notebook_output(project, a, agent):
    nid, cid, oid = _req(a, 'notebook'), _req(a, 'cell'), _req(a, 'output')
    _, base = _output(project, nid, cid, oid)
    _consent(project, [a.get('engine') or base['engine']])
    rec = notebooks.fork_output(
        project,
        nid,
        cid,
        oid,
        engine=a.get('engine') or None,
        settings=_object(a.get('settings'), 'settings'),
        text=a.get('text'),
        seed=a.get('seed'),
        emphasis=_object(a.get('emphasis'), 'emphasis'),
        phonemes=a.get('phonemes'),
        label=a.get('label') or None,
        note=a.get('note') or '',
        log=_quiet,
        by=agent,
        origin=a.get('why') or '',
    )
    return {'made': rec['id'], 'new': _output_view(project, rec), 'base': _output_view(project, base)}


def _own_note(regions, rid, agent):
    """An agent may change or delete only its own region notes."""
    if not rid:
        return
    n = next((n for n in regions or [] if n.get('id') == rid), None)
    if n is None:
        raise SystemExit('This note no longer exists. Refresh the project.')
    if n.get('by') != agent:
        who = n.get('by') or 'the person'
        raise SystemExit(f'This note is by {who}: you can change only your own notes. Add a new note instead.')


def _t_add_region_note(project, a, agent):
    target = _target(a)
    change = {
        'id': a.get('id') or None,
        'start_s': _num(a.get('start_s'), 'start_s'),
        'end_s': _num(a.get('end_s'), 'end_s'),
        'text': a.get('text'),
        'delete': bool(a.get('delete')),
        'by': agent,
    }
    if a.get('kind') is not None:
        change['kind'] = a['kind']
    if target[0] == 'notebook':
        _, nid, cid, oid = target
        _own_note(_output(project, nid, cid, oid)[1].get('regions'), change['id'], agent)
        out = notebooks.update_output(project, nid, cid, oid, region=change, who=agent)
        return {'regions': out['regions']}
    _, line, take = target
    rec = _take(project, line, take)
    _own_note(rec.get('regions'), change['id'], agent)
    return {'regions': project.store.region_note(line, take, rec.get('created'), change, who=agent)}


def _t_add_critique(project, a, agent):
    target = _target(a)
    fields = {
        'summary': a.get('summary'),
        'start_s': _num(a.get('start_s'), 'start_s'),
        'end_s': _num(a.get('end_s'), 'end_s'),
        'suggested_settings': _object(a.get('suggested_settings'), 'suggested_settings'),
        'suggested_text': a.get('suggested_text'),
        'suggested_engine': a.get('suggested_engine') or None,
    }
    if fields['suggested_engine']:
        find(fields['suggested_engine'], project=project)  # an engine the studio can switch to
    if target[0] == 'notebook':
        _, nid, cid, oid = target
        c = notebooks.add_critique(project, nid, cid, oid, fields, agent)
        return {'critique': c, 'critiques': _critiques(_output(project, nid, cid, oid)[1])}
    _, line, take = target
    c = project.store.add_critique(line, take, fields, agent)
    return {'critique': c, 'critiques': _critiques(_take(project, line, take))}


def _t_slice_audio(project, a, agent):
    target = _target(a)
    if target[0] == 'notebook':
        _, nid, cid, oid = target
        _, rec = _output(project, nid, cid, oid)
        name = f'nb-{nid}-{cid}-{oid}'
        if not rec.get('file'):
            raise SystemExit('this output has no audio file')
    else:
        _, line, take = target
        rec = _take(project, line, take)
        name = f'{line}-{take}'
    pad = a.get('pad_s')
    res = slicing.slice_project_audio(
        project, rec['file'], name, a.get('start_s'), a.get('end_s'), slicing.DEFAULT_PAD_S if pad is None else pad
    )
    res['text'] = rec.get('source_text') or rec.get('text')
    res['regions_in_slice'] = [
        r for r in rec.get('regions') or [] if r.get('start_s', 0) < res['clip_end_s'] and r.get('end_s', 0) > res['clip_start_s']
    ]
    return res


HANDLERS = {
    'overview': _t_overview,
    'listening_notes': _t_listening_notes,
    'get_messages': _t_get_messages,
    'reply': _t_reply,
    'make_take': _t_make_take,
    'pick': _t_pick,
    'note': _t_note,
    'phonemize': _t_phonemize,
    'engine_guide': _t_engine_guide,
    'list_notebooks': _t_list_notebooks,
    'read_notebook': _t_read_notebook,
    'add_notebook_cell': _t_add_notebook_cell,
    'fork_notebook_output': _t_fork_notebook_output,
    'add_region_note': _t_add_region_note,
    'add_critique': _t_add_critique,
    'slice_audio': _t_slice_audio,
}


def call(project, name, a, agent='claude'):
    """Run one tool on `project` (a Project; None only for list_projects). What it writes is signed `agent` (or the
    tool's own `agent` argument), normalized by agent_slug."""
    a = dict(a or {})
    agent = agent_slug(a.get('agent') or agent)
    if name == 'list_projects':
        return _list_projects()
    handler = HANDLERS.get(name)
    if handler is None:
        raise SystemExit(f'unknown tool {name}')
    if project is None:
        raise SystemExit('give `project` (see list_projects)')
    return handler(project, a, agent)


def serve(config_path=None):
    """Speak MCP over stdin/stdout. `config_path`: the default project (None: every project on the list, chosen per
    call with `project`). The config is not read until a tool needs it."""
    # Windows pipes may default to the system code page. MCP stdio always uses UTF-8.
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', newline='\n')
    out = sys.stdout
    sys.stdout = sys.stderr  # anything printed by mistake goes to stderr, never into the protocol
    client = {'agent': agent_slug(os.environ.get('TTS_TAKES_AGENT') or 'agent')}
    specs.configured_classes_only = True  # an agent's engine name never imports a module of its choosing

    def send(msg):
        out.write(json.dumps(msg, ensure_ascii=False) + '\n')
        out.flush()

    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            send({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'parse error'}})
            continue
        if not isinstance(msg, dict):
            send({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'invalid request'}})
            continue
        mid, method, params = msg.get('id'), msg.get('method'), msg.get('params') or {}
        if mid is None:
            continue  # a notification, e.g. notifications/initialized
        if not isinstance(params, dict):
            send({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32602, 'message': 'params must be an object'}})
            continue
        if method == 'initialize':
            info = params.get('clientInfo') if isinstance(params.get('clientInfo'), dict) else {}
            client['agent'] = agent_slug(info.get('name') or os.environ.get('TTS_TAKES_AGENT') or 'agent')
            send(
                {
                    'jsonrpc': '2.0',
                    'id': mid,
                    'result': {
                        'protocolVersion': params.get('protocolVersion', '2025-06-18'),
                        'capabilities': {'tools': {}},
                        'serverInfo': {'name': 'tts-takes', 'version': __version__},
                        'instructions': INSTRUCTIONS,
                    },
                }
            )
        elif method == 'ping':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {}})
        elif method == 'tools/list':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': TOOLS}})
        elif method == 'tools/call':
            try:
                name, args = params.get('name'), params.get('arguments') or {}
                if not isinstance(args, dict):
                    raise SystemExit('arguments must be an object')
                if name not in TOOL_NAMES:
                    raise SystemExit(f'unknown tool {name}')
                project = None if name == 'list_projects' else _resolve_project(config_path, args.get('project'))
                result = call(project, name, args, agent=client['agent'])
                send(
                    {
                        'jsonrpc': '2.0',
                        'id': mid,
                        'result': {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False, indent=1)}]},
                    }
                )
            except BaseException as e:  # SystemExit for user-level errors included
                if isinstance(e, KeyboardInterrupt):
                    raise
                if not isinstance(e, SystemExit):
                    traceback.print_exc()
                send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': str(e)}], 'isError': True}})
        else:
            send({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': f'unknown method {method}'}})
