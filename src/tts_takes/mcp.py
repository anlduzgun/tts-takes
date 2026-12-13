"""An MCP server (stdio) that lets Claude Code, or any MCP client, work on a tts-takes project with you:
read the lines, takes and their measurements, read your messages from the page, make new takes with changed settings,
text, phonemes or emphasis, pick, write notes, and answer you on the page.

    claude mcp add tts-takes -- /path/to/.venv-kokoro/bin/tts-takes mcp /path/to/project/tts-takes.toml

No MCP library is needed: this speaks JSON-RPC 2.0 over stdin/stdout directly. Nothing may print to stdout except
protocol messages, so engines run with their output captured.
"""

import json
import sys
import traceback

from . import __version__, messages, notebooks
from .generate import ensure_measured, make_variant, phonemize, variant_info
from .project import Project
from .specs import find, known

INSTRUCTIONS = """tts-takes: narration recorded with local text-to-speech, several takes per line, picked by ear on a local page
(usually http://localhost:8765) by the person you are working with.

Use listening_notes for feedback on specific audio ranges and get_messages for requests. You cannot hear the audio.
Consider the measurements (duration, loudness, pauses, rough median pitch and pitch spread in semitones) alongside
the person's feedback. Explain the limits of measurements and ask the person to listen to your new takes on the page.

The page works like a shared notebook: the person writes there, you answer there. Typical loop: get_messages ->
overview (or the line it is about) -> make_take a few variations that each change one thing -> reply with
line, takes=[the new takes] and answers=[the message ids], saying in one or two sentences what each take changed. Keep
replies short. Do not pick takes yourself unless asked. Takes marked hidden_by_person were rejected: do not build on
them unless asked.

What tends to work: shorter sentences with the important word last; a comma or dash before a word to set it apart.
Chatterbox: lower cfg = slower and more deliberate (0.25 for calm documentary narration), exaggeration 0.3-0.5 calm,
higher is livelier and faster; a new seed gives a different performance. Kokoro: speed, sentence_pause and clause_pause
are exact; voices can be blended ("am_onyx:0.7+am_adam:0.3"); it has no seed. With Kokoro, emphasis.gain_db (0-9) and
emphasis.pause_ms (0-700) act exactly on the [[marked]] words of the text, and phonemes (IPA, see phonemize) can move
stress: ˈ main stress before a syllable, ˌ secondary, ː longer sound. Change the text of a take, not the script file,
unless the person asks for the script to change.

Never use a recording of a real person as a reference clip without that person's consent. Chatterbox output carries
an AI watermark; there is no way to turn it off here, and you should not look for one."""


def _tool(name, description, props=None, required=()):
    return {
        'name': name,
        'description': description,
        'inputSchema': {'type': 'object', 'properties': props or {}, 'required': list(required)},
    }


STR = {'type': 'string'}
TOOLS = [
    _tool(
        'overview',
        'Every line of the script with its takes: settings, who made them, duration, loudness, pauses, '
        'pitch, which one is picked, notes, and open messages. Give `line` to see only one line in full detail.',
        {'line': {**STR, 'description': 'a line id, e.g. "03"'}},
    ),
    _tool(
        'listening_notes',
        'Read whole-take and timed feedback in Audio Notebooks and Script Studio. '
        'Includes audio paths relative to the project output folder. start_s and end_s are seconds.',
    ),
    _tool(
        'get_messages',
        'Messages the person wrote to you on the page (open ones unless include_done).',
        {'include_done': {'type': 'boolean'}},
    ),
    _tool(
        'reply',
        "Write a message in the notebook on the page. `answers`: ids of the person's messages this answers "
        '(they are marked answered). `takes`: names of takes of `line` you want listened to; the page shows them as '
        'buttons that play each one or compare it with the take it came from.',
        {
            'text': STR,
            'line': STR,
            'variant': STR,
            'answers': {'type': 'array', 'items': {'type': 'integer'}},
            'takes': {'type': 'array', 'items': STR},
        },
        ['text'],
    ),
    _tool(
        'make_take',
        'Make a new take of one line starting from an existing take (`base`) with some things changed. '
        'Blocks until it is made (Kokoro ~1-3 s, Chatterbox ~10-30 s incl. loading) and returns its measurements next '
        "to the base's. Only what you pass changes; with nothing changed it is a new seed (Chatterbox only).",
        {
            'line': STR,
            'base': {**STR, 'description': 'take or variant name, e.g. "cb-onyx-s7" or "kokoro-adam~3"'},
            'settings': {'type': 'object', 'description': 'engine settings to change, see engine_guide'},
            'engine': {**STR, 'description': 'switch engine (settings then start from its defaults)'},
            'text': {**STR, 'description': 'what to say instead of the script line; [[word]] marks emphasis'},
            'phonemes': {**STR, 'description': 'Kokoro only: IPA to read instead of the text'},
            'emphasis': {
                'type': 'object',
                'properties': {'gain_db': {'type': 'number'}, 'pause_ms': {'type': 'number'}},
                'description': 'Kokoro only: raise the [[marked]] words / put silence before them',
            },
            'seed': {'type': 'integer'},
            'why': {**STR, 'description': 'one short phrase shown on the page, e.g. "slower, stress on born"'},
        },
        ['line', 'base'],
    ),
    _tool(
        'pick',
        'Choose the take of a line that goes into the export (only when the person asked you to).',
        {'line': STR, 'variant': STR},
        ['line', 'variant'],
    ),
    _tool(
        'note',
        'Write the note of a take (shown on its card and kept in the export manifest). Empty text removes it.',
        {'line': STR, 'variant': STR, 'text': STR},
        ['line', 'variant', 'text'],
    ),
    _tool(
        'phonemize',
        'The phonemes (IPA) Kokoro would read for a text, to edit and pass to make_take.',
        {'text': STR, 'voice': STR},
        ['text'],
    ),
    _tool('engine_guide', 'The settings of each engine with their ranges and what they do.'),
]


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
        defaults = find(inf['engine']).defaults
        d['settings'] = (
            inf['settings']
            if detail
            else {k: x for k, x in inf['settings'].items() if x != defaults.get(k) or k in ('voice', 'ref')}
        )
        if not find(inf['engine']).deterministic:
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


def _listening_notes(project, notes):
    result = []

    def append(rec, note, hidden, **location):
        if note or rec.get('regions'):
            result.append(
                {
                    **location,
                    'file': rec.get('file'),
                    'engine': rec.get('engine'),
                    'text': rec.get('source_text') or rec.get('text'),
                    'note': note,
                    'regions': rec.get('regions', []),
                    'hidden_by_person': hidden,
                }
            )

    hidden = project.store.hidden()
    for line, takes in project.store.takes().items():
        for name, rec in takes.items():
            append(rec, notes.get(f'{line}/{name}', ''), name in hidden.get(line, []), line=line, take=name)
    for info in notebooks.list_notebooks(project):
        nb = notebooks.get_notebook(project, info['id'])
        for cell in nb['cells']:
            for rec in cell.get('outputs', []):
                append(
                    rec,
                    rec.get('note', ''),
                    bool(rec.get('hidden')),
                    notebook=info['id'],
                    cell=cell['id'],
                    output=rec['id'],
                    label=rec.get('label'),
                    starred=bool(rec.get('starred')),
                )
    return {'audio_root': project.out, 'takes': result}


def call(project, name, a):
    picks, notes = project.store.picks(), project.store.notes()
    if name == 'listening_notes':
        return _listening_notes(project, notes)
    if name == 'overview':
        ensure_measured(project)
        lines = [project.line(a['line'])] if a.get('line') else project.lines
        return {
            'title': project.cfg.get('title'),
            'target_lufs': project.target_lufs,
            'lines': [_summary(project, l, picks, notes, detail=bool(a.get('line'))) for l in lines],
            'open_messages': messages.open_messages(project),
            'note': 'pauses = [start_s, length_s] of silences inside the take; pitch is rough (autocorrelation).',
        }
    if name == 'get_messages':
        return messages.all_messages(project) if a.get('include_done') else messages.open_messages(project)
    if name == 'reply':
        if a.get('takes'):
            if not a.get('line'):
                raise SystemExit('give `line` when naming takes')
            have = project.store.takes_of(a['line'])
            missing = [t for t in a['takes'] if t not in have]
            if missing:
                raise SystemExit(f'line {a["line"]} has no take {", ".join(missing)}')
        mid = messages.add(
            project, 'claude', a['text'], a.get('line'), a.get('variant'), set(a.get('answers') or []), a.get('takes')
        )
        return {'ok': True, 'id': mid}
    if name == 'make_take':
        log = []
        v = make_variant(
            project,
            a['line'],
            a['base'],
            settings=a.get('settings'),
            text=a.get('text'),
            phonemes=a.get('phonemes'),
            emphasis=a.get('emphasis'),
            seed=a.get('seed'),
            engine=a.get('engine'),
            by='claude',
            note=a.get('why', ''),
            log=log.append,
        )
        s = _summary(project, project.line(a['line']), picks, notes)
        return {
            'made': v,
            'new': next(t for t in s['takes'] if t['take'] == v),
            'base': next((t for t in s['takes'] if t['take'] == a['base']), None),
        }
    if name == 'pick':
        project.line(a['line'])
        project.store.pick(a['line'], a['variant'], who='claude')
        return {'ok': True}
    if name == 'note':
        project.store.note(a['line'], a['variant'], a['text'], who='claude')
        return {'ok': True}
    if name == 'phonemize':
        settings = {**find('kokoro').defaults, **({'voice': a['voice']} if a.get('voice') else {})}
        return {'phonemes': phonemize(project, 'kokoro', settings, a['text'])}
    if name == 'engine_guide':
        return {
            n: {
                'about': find(n).about,
                'defaults': find(n).defaults,
                'controls': find(n).controls,
                'has_seed': not find(n).deterministic,
                'word_timings_for_emphasis': find(n).timed,
                'reads_phonemes': find(n).phonemes,
            }
            for n in known()
        }
    raise SystemExit(f'unknown tool {name}')


def serve(config_path):
    out = sys.stdout
    sys.stdout = sys.stderr  # anything printed by mistake goes to stderr, never into the protocol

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
        mid, method, params = msg.get('id'), msg.get('method'), msg.get('params') or {}
        if mid is None:
            continue  # a notification, e.g. notifications/initialized
        if method == 'initialize':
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
                result = call(Project(config_path), params.get('name'), params.get('arguments') or {})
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
