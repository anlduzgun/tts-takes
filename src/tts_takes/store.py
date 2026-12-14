"""The one place a project's state is read and written: takes, picks, notes, hidden takes and messages.

The page, the MCP server, generation, export and the command line all go through `project.store`, never through the
files themselves, so the storage can change underneath them (design 2: readable files per line and take, and a log of
who did what) without touching any of them. Every write says who made it (`who`: "you", "config", "claude", ...).

The state lives in the project's `out` folder:

    audio/<line>/<take>.wav    a take
    audio/<line>/<take>.json   what it was made with and its measurements, next to it (engine, settings, seed, text,
                               created, dur, lufs, ...); written by tts-takes only
    log.jsonl                  every change, one JSON object per line, only ever added to: who did what, when
    messages.json              [{id, from, text, line, variant, takes, answers, time, done}]

and next to the script, one note per line (linenotes.py), which you can read and change too:

    lines/<line>.md            pick, status and hidden takes in the front matter, your notes under ## Notes, and the
                               takes and their history in a part tts-takes writes

Projects made before this kept every take in one takes.json and the picks, notes and hidden takes in picks.json,
notes.json and hidden.json. They are turned into the files above the first time the project is opened; the old files
are kept in .tts-takes/old/.

Writes happen under the project's lock, so the page, Claude and the terminal never overwrite each other.
"""

import glob
import html
import json
import math
import os
import re
import secrets as pysecrets
import time
import uuid

from .linenotes import LineNote, new_note
from .platform_io import relative_path

FILES = ()
LEGACY_STATE = ('picks.json', 'notes.json', 'hidden.json')
LEGACY_MESSAGES = 'messages.json'
LOG = 'log.jsonl'
LEGACY_TAKES = 'takes.json'
NUMBERS = re.compile(r'\[\s*(-?[\d.]+(?:e-?\d+)?(?:,\s*-?[\d.]+(?:e-?\d+)?)*)\s*\]')


def _dump(rec):
    """JSON a person can read: one key per line, lists of numbers (the waveform outline) on one line."""
    text = json.dumps(rec, indent=1, ensure_ascii=False)
    return NUMBERS.sub(lambda m: '[' + ', '.join(x.strip() for x in m.group(1).split(',')) + ']', text) + '\n'


def _write(path, rec):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(_dump(rec))
    os.replace(tmp, path)


def _read(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


REGION_KINDS = ('note', 'critique')
CRITIQUE_STATUSES = ('open', 'applied', 'dismissed')
EPS = 1e-6
SAFE_NAME = re.compile(r'[A-Za-z0-9_.~-]+')


def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%S')


def _is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def change_region(rec, change):
    """Modify one note on the current recording. Call under the project lock.

    A note is {id, start_s, end_s, text}; an agent's note also says who wrote it (`by`, with `created` filled in
    when it is new) and may say what it is (`kind`: note or critique). Editing a note keeps its author, time and kind
    unless the change gives new ones; a note written without `by` (by the person on the page) gets no other keys."""
    regions = list(rec.get('regions') or [])
    rid = change.get('id')
    existing = None
    if rid:
        existing = next((n for n in regions if n.get('id') == rid), None)
        if not existing:
            raise SystemExit('This note no longer exists. Refresh the project.')
        regions.remove(existing)
    if change.get('delete'):
        if not rid:
            raise SystemExit('Choose a note to delete.')
    else:
        text = str(change.get('text') or '').strip()
        if not text:
            raise SystemExit('Write a note before saving.')
        a, b = change.get('start_s'), change.get('end_s')
        duration = rec.get('dur') or 0
        if not (_is_number(a) and _is_number(b)) or not (0 <= a < b <= duration) or b - a < 0.05 - EPS:
            raise SystemExit('Select at least 0.05 seconds within the recording.')
        kind = change.get('kind')
        if kind is not None and kind not in REGION_KINDS:
            raise SystemExit(f'A note is a "note" or a "critique", not "{kind}".')
        note = {'id': rid or uuid.uuid4().hex, 'start_s': a, 'end_s': b, 'text': text}
        for k in ('by', 'created', 'kind'):  # an edit keeps who wrote the note, when, and what it is
            if existing and existing.get(k) is not None:
                note[k] = existing[k]
        by = str(change.get('by') or '').strip()
        if by:
            note['by'] = by
            if not existing and not change.get('created'):
                note['created'] = _now()
        if change.get('created'):
            note['created'] = str(change['created'])
        if kind is not None:
            note['kind'] = kind
        regions.append(note)
        regions.sort(key=lambda n: n['start_s'])
    rec['regions'] = regions
    return regions


def _text_or_none(v, what):
    if v is None:
        return None
    if not isinstance(v, str):
        raise SystemExit(f'{what} must be text.')
    v = v.strip()
    return v or None


def make_critique(fields, who, duration):
    """A new structured critique of a recording `duration` seconds long (see the contract in store.py's callers):
    {id, by, created, summary, start_s, end_s, suggested_settings, suggested_text, suggested_engine, status}."""
    fields = dict(fields or {})
    summary = ' '.join(str(fields.get('summary') or '').split())
    if not summary:
        raise SystemExit('Write a summary for the critique.')
    a, b = fields.get('start_s'), fields.get('end_s')
    if (a is None) != (b is None):
        raise SystemExit('Give both start_s and end_s, or neither.')
    if a is not None:
        if not (_is_number(a) and _is_number(b)):
            raise SystemExit('start_s and end_s must be finite numbers of seconds.')
        dur = duration if _is_number(duration) else 0
        if not (0 <= a < b <= dur + EPS):
            raise SystemExit(f'Choose a range within the recording (0 to {dur:.3f} s) with start_s before end_s.')
    settings = fields.get('suggested_settings')
    if settings is not None and not isinstance(settings, dict):
        raise SystemExit('suggested_settings must be an object of engine settings.')
    status = fields.get('status') or 'open'
    if status not in CRITIQUE_STATUSES:
        raise SystemExit(f'A critique is open, applied or dismissed, not "{status}".')
    return {
        'id': 'cr_' + pysecrets.token_hex(4),
        'by': str(who or '').strip() or 'agent',
        'created': _now(),
        'summary': summary,
        'start_s': a,
        'end_s': b,
        'suggested_settings': dict(settings) if settings else None,
        'suggested_text': _text_or_none(fields.get('suggested_text'), 'suggested_text'),
        'suggested_engine': _text_or_none(fields.get('suggested_engine'), 'suggested_engine'),
        'status': status,
    }


def set_critique_status(rec, critique_id, status, who='you'):
    """Mark one critique of a recording open, applied or dismissed. Returns {critique, critiques}."""
    if status not in CRITIQUE_STATUSES:
        raise SystemExit(f'A critique is open, applied or dismissed, not "{status}".')
    critiques = [c for c in rec.get('critiques') or [] if isinstance(c, dict)]
    c = next((c for c in critiques if c.get('id') == critique_id), None)
    if c is None:
        raise SystemExit(f'critique "{critique_id}" not found')
    c['status'] = status
    c['status_by'] = str(who or '').strip() or 'you'
    c['status_changed'] = _now()
    rec['critiques'] = critiques
    return {'critique': c, 'critiques': critiques}


def _duration(rec, wav):
    """A recording's length: from its record, else measured from its file (older records may lack it)."""
    if _is_number(rec.get('dur')):
        return rec['dur']
    try:
        import soundfile as sf

        info = sf.info(wav)
        return info.frames / info.samplerate
    except Exception:
        return 0


class Store:
    def __init__(self, project):
        self.p = project
        self._converted = False

    # --- takes: a .json next to every .wav --------------------------------------------------------------------------
    def _info(self, line, name):
        return self.p.file('audio', line, name + '.json')

    def _record(self, line, name, path):
        rec = _read(path)
        rec['file'] = f'audio/{line}/{name}.wav'  # where the take is, from where its .json is
        return rec

    def _convert(self):
        """Turn the files of an older project into today's (once; the old files are kept in .tts-takes/old/)."""
        if self._converted:
            return
        self._converted = True
        self._convert_takes()
        self._convert_state()
        self._convert_messages()

    def _convert_messages(self):
        """messages.json into message events in the log, with their own times."""
        if not os.path.exists(self.p.file(LEGACY_MESSAGES)):
            return
        with self.p.locked():
            if not os.path.exists(self.p.file(LEGACY_MESSAGES)):
                return
            msgs = self.p.load(LEGACY_MESSAGES, [])
            known = {e.get('id') for e in self.history() if e.get('what') == 'message'}
            for m in sorted(msgs, key=lambda m: m['id']):
                if m['id'] in known:
                    continue
                self.log(
                    m['from'],
                    'message',
                    id=m['id'],
                    line=m.get('line'),
                    take=m.get('variant'),
                    text=m['text'],
                    takes=m.get('takes') or None,
                    answers=m.get('answers') or None,
                    sent=m.get('time'),
                    how='from messages.json',
                )
            answered = {a for m in msgs for a in m.get('answers') or []}
            done = [m['id'] for m in msgs if m['from'] == 'you' and m.get('done') and m['id'] not in answered]
            if done:
                self.log('tts-takes', 'done', ids=sorted(done), how='from messages.json')
            self._keep_old(LEGACY_MESSAGES)
        self.log('tts-takes', 'convert', count=len(msgs), why='messages.json turned into events in the log')

    def outdated_files(self):
        """Files of an older tts-takes that opening the project turns into today's (see _convert)."""
        old = [n for n in (LEGACY_TAKES, *LEGACY_STATE, LEGACY_MESSAGES) if os.path.exists(self.p.file(n))]
        if not os.path.isdir(self.p.lines_dir):
            old.append('(no lines/ notes yet)')
        return old

    def convert(self):
        """Turn an older project's files into today's now (opening the project does the same)."""
        self._converted = False
        self._convert()

    def _keep_old(self, name):
        os.makedirs(self.p.file('.tts-takes', 'old'), exist_ok=True)
        os.replace(self.p.file(name), self.p.file('.tts-takes', 'old', name))

    def _convert_state(self):
        """picks.json, notes.json and hidden.json into line notes; and a note for every line when there are none."""
        legacy = [n for n in LEGACY_STATE if os.path.exists(self.p.file(n))]
        if not legacy and os.path.isdir(self.p.lines_dir):
            return
        with self.p.locked():
            legacy = [n for n in LEGACY_STATE if os.path.exists(self.p.file(n))]
            if not legacy and os.path.isdir(self.p.lines_dir):
                return
            picks, notes, hidden = (self.p.load(n, {}) for n in LEGACY_STATE)
            by_line = {}
            for key, text in notes.items():
                line, _, take = key.partition('/')
                by_line.setdefault(line, {})[take] = text
            ids = [l['id'] for l in self.p.lines]
            ids += [i for i in sorted({*picks, *by_line, *hidden}) if i not in ids]

            def fill(line):
                def fn(n):
                    if picks.get(line) and not n.get('pick'):
                        n.set('pick', picks[line])
                        n.set('status', 'picked')
                        self.log('tts-takes', 'pick', line=line, take=picks[line], how='from picks.json')
                    if hidden.get(line):
                        n.set('hidden', sorted(set(_as_list(n.get('hidden'))) | set(hidden[line])))
                        for take in hidden[line]:
                            self.log('tts-takes', 'hide', line=line, take=take, how='from hidden.json')
                    for take, text in by_line.get(line, {}).items():
                        if take not in n.notes():
                            n.set_note(take, text)
                            self.log(
                                'tts-takes', 'note', line=line, take=take, text=' '.join(text.split()), how='from notes.json'
                            )

                return fn

            for line in ids:
                self._edit(line, fill(line))
            for n in legacy:
                self._keep_old(n)
        if legacy:
            self.log('tts-takes', 'convert', count=len(ids), why=f'{", ".join(legacy)} turned into notes in lines/')

    def _convert_takes(self):
        old = self.p.file(LEGACY_TAKES)
        if not os.path.exists(old):
            return
        with self.p.locked():
            if not os.path.exists(old):  # another process did it meanwhile
                return
            n = 0
            for line, takes in _read(old).items():
                for name, rec in takes.items():
                    path = self._info(line, name)
                    if not os.path.exists(path):
                        _write(path, {k: v for k, v in rec.items() if k != 'file'})
                        n += 1
            self._keep_old(LEGACY_TAKES)
        self.log('tts-takes', 'convert', count=n, why='takes.json split into a .json next to every take')

    def takes(self):
        """{line: {take: record}} for every take that was made."""
        self._convert()
        out = {}
        for path in sorted(glob.glob(os.path.join(glob.escape(self.p.file('audio')), '*', '*.json'))):
            line, name = os.path.basename(os.path.dirname(path)), os.path.basename(path)[:-5]
            if line.startswith('_nb_'):
                continue
            try:
                out.setdefault(line, {})[name] = self._record(line, name, path)
            except (OSError, ValueError):  # half-written by a process that died: skip it
                continue
        return out

    def takes_of(self, line):
        self._convert()
        out = {}
        for path in sorted(glob.glob(os.path.join(glob.escape(self.p.file('audio', line)), '*.json'))):
            name = os.path.basename(path)[:-5]
            try:
                out[name] = self._record(line, name, path)
            except (OSError, ValueError):
                continue
        return out

    def take(self, line, name):
        self._convert()
        path = self._info(line, name)
        try:
            return self._record(line, name, path)
        except (OSError, ValueError):
            return None

    # --- line notes: pick, status, hidden takes and notes --------------------------------------------------------
    def _note_path(self, line):
        return os.path.join(self.p.lines_dir, line + '.md')

    def _notes(self):
        """{line: LineNote} for every note in lines/. Changes made in the notes themselves are noticed here."""
        self._convert()
        out = self._read_notes()
        if not getattr(self, '_noticed', False):
            self._noticed = True
            if self._notice_hand_edits(out):
                out = self._read_notes()
        return out

    def _read_notes(self):
        out = {}
        for path in sorted(glob.glob(os.path.join(glob.escape(self.p.lines_dir), '*.md'))):
            try:
                with open(path, encoding='utf-8') as f:
                    out[os.path.basename(path)[:-3]] = LineNote(f.read())
            except OSError:
                continue
        return out

    def _notice_hand_edits(self, notes):
        """A pick, note or hidden take changed in a note itself (in Obsidian, say) goes into the log like any other
        change, and the note's own parts follow. Returns the lines that changed."""
        pick, note, hid = {}, {}, {}
        for e in self.history():
            line, take, what = e.get('line'), e.get('take'), e.get('what')
            if not line:
                continue
            if what in ('pick', 'unpick'):
                pick[line] = take if what == 'pick' else None
            elif what == 'note' and take:
                note[(line, take)] = e.get('text') or ''
            elif what in ('hide', 'show') and take:
                hid[(line, take)] = what == 'hide'
        now_pick = {line: str(n.get('pick')) for line, n in notes.items() if n.get('pick')}
        now_note = {(line, t): ' '.join(x.split()) for line, n in notes.items() for t, x in n.notes().items()}
        now_hid = {(line, str(t)): True for line, n in notes.items() for t in _as_list(n.get('hidden'))}
        changed = set()
        how = 'in the note'
        for line in sorted({*now_pick, *pick}):
            if now_pick.get(line) != pick.get(line):
                p = now_pick.get(line)
                self.log('you', 'pick' if p else 'unpick', line=line, take=p, before=pick.get(line), how=how)
                changed.add(line)
        for key in sorted({*now_note, *note}):
            if now_note.get(key, '') != note.get(key, ''):
                self.log('you', 'note', line=key[0], take=key[1], text=now_note.get(key, ''), how=how)
                changed.add(key[0])
        for key in sorted({*now_hid, *hid}):
            if now_hid.get(key, False) != hid.get(key, False):
                self.log('you', 'hide' if now_hid.get(key) else 'show', line=key[0], take=key[1], how=how)
                changed.add(key[0])
        if changed:
            self.refresh(sorted(changed))
        return changed

    def picks(self):
        return {line: str(n.get('pick')) for line, n in self._notes().items() if n.get('pick')}

    def notes(self):
        """{"line/take": text}"""
        return {f'{line}/{take}': text for line, n in self._notes().items() for take, text in n.notes().items()}

    def hidden(self):
        """{line: [take, ...]}"""
        out = {}
        for line, n in self._notes().items():
            h = _as_list(n.get('hidden'))
            if h:
                out[line] = sorted(str(x) for x in h)
        return out

    def _edit(self, line, fn=None):
        """Change a line's note under the lock: read it again, apply fn, write tts-takes' own parts anew."""
        with self.p.locked():
            path = self._note_path(line)
            try:
                with open(path, encoding='utf-8') as f:
                    old = f.read()
            except FileNotFoundError:
                old = None
            n = LineNote(old) if old is not None else new_note(line)
            result = fn(n) if fn else None
            self._render(line, n)
            text = n.text()
            if text != old:
                os.makedirs(self.p.lines_dir, exist_ok=True)
                tmp = path + '.tmp'
                with open(tmp, 'w', encoding='utf-8') as f:
                    f.write(text)
                os.replace(tmp, path)
            return result

    def refresh(self, lines=None):
        """Write tts-takes' parts of these lines' notes again (every line of the script without `lines`); returns the
        lines whose note changed."""
        changed = []
        for line in lines if lines is not None else [l['id'] for l in self.p.lines]:
            path = self._note_path(line)
            before = open(path, encoding='utf-8').read() if os.path.exists(path) else None
            self._edit(line)
            if open(path, encoding='utf-8').read() != before:
                changed.append(line)
        return changed

    def _link(self, file):
        """A take's audio as Obsidian finds it from the line's note: a path relative to the note (`../takes/audio/a/k.wav`),
        which Obsidian resolves from the note's folder. It plays when the vault you open holds both the note and the
        audio, whichever folder that is; with `out` outside the project, open the folder that holds both."""
        rel = relative_path(self.p.file(file), self.p.lines_dir).replace(os.sep, '/')
        return rel if rel.startswith('../') else './' + rel

    def _render(self, line, n):
        from .project import outdated

        l = next((x for x in self.p.lines if x['id'] == line), None)
        if l:
            n.set('max', l['max'])
            quote = '> ' + re.sub(r'\[\[(.+?)\]\]', r'**\1**', l['text'])
        else:
            quote = '> *This line is not in the script any more.*'
        n.set_block('text', quote, top=True)
        takes = self.takes_of(line)
        order = [t for t in self.p.takes if t in takes]
        order += sorted((t for t in takes if t not in order), key=lambda t: (takes[t].get('created') or '', t))
        pick, hidden = n.get('pick'), [str(x) for x in _as_list(n.get('hidden'))]
        rows = []
        for t in order:
            r = takes[t]
            made = ' · '.join(
                x
                for x in (
                    r.get('engine'),
                    (r.get('settings') or {}).get('voice') or None,
                    f'seed {r["seed"]}' if r.get('seed') is not None and r.get('engine') != 'kokoro' else None,
                )
                if x
            )
            flags = ', '.join(x for x in ('old text' if l and outdated(l, r) else '', 'hidden' if t in hidden else '') if x)
            listen = f'![[{self._link(r["file"])}]]'
            dur = f'{r["dur"]:.2f} s' if isinstance(r.get('dur'), (int, float)) else ''
            name = f'**{t}**' if t == pick else t
            cells = ['✓' if t == pick else '', name, made, dur, r.get('lufs', ''), r.get('by', ''), flags, listen]
            rows.append('| ' + ' | '.join(str(c) for c in cells) + ' |')
        table = (
            ['| | take | made with | length | LUFS | by | | |', '|---|---|---|---|---|---|---|---|', *rows]
            if rows
            else ['No takes yet.']
        )
        ranges = [
            f'- {t} · {n["start_s"]:.3f}–{n["end_s"]:.3f} s · {html.escape(" ".join(n["text"].split()), quote=False)}'
            + (f' ({n["by"]})' if n.get('by') else '')
            for t in order
            for n in takes[t].get('regions', [])
        ]
        if ranges:
            table.extend(['', '## Region notes', *ranges])
        crits = [
            f'- {t} · {c.get("status", "open")} · {c.get("by") or "?"}'
            + (f' · {c["start_s"]:.3f}–{c["end_s"]:.3f} s' if _is_number(c.get('start_s')) and _is_number(c.get('end_s')) else '')
            + f' · {html.escape(" ".join(str(c.get("summary") or "").split()), quote=False)}'
            for t in order
            for c in takes[t].get('critiques') or []
            if isinstance(c, dict)
        ]
        if crits:
            table.extend(['', '## Critiques', *crits])
        events = [e for e in self.history(line) if e.get('what') != 'convert'][-30:]
        hist = [f'- {e["time"][:16].replace("T", " ")} · {_event(e)}' for e in events] or ['- nothing yet']
        n.set_block('takes', '\n'.join(['## Takes', *table, '', '## History', *hist]))

    def messages(self, open_only=False):
        """The notebook, built from the log's message events: [{id, from, text, line, variant, takes, answers, time,
        done}], oldest first. A message from "you" is done once answered or marked done."""
        self._convert()
        msgs = {}
        for e in self.history():
            what = e.get('what')
            if what == 'message' and isinstance(e.get('id'), int):
                msgs[e['id']] = {
                    'id': e['id'],
                    'from': e.get('who'),
                    'text': e.get('text', ''),
                    'line': e.get('line'),
                    'variant': e.get('take'),
                    'takes': e.get('takes') or [],
                    'answers': e.get('answers') or [],
                    'time': e.get('sent') or e['time'].replace('T', ' '),
                    'done': e.get('who') != 'you',
                }
                for a in e.get('answers') or []:
                    if a in msgs:
                        msgs[a]['done'] = True
            elif what in ('done', 'reopen'):
                for i in e.get('ids') or []:
                    if i in msgs:
                        msgs[i]['done'] = what == 'done'
        out = sorted(msgs.values(), key=lambda m: m['id'])
        return [m for m in out if m['from'] == 'you' and not m['done']] if open_only else out

    def watched(self):
        """The files whose change means the state changed (every change through the store adds to the log)."""
        notes = sorted(glob.glob(os.path.join(glob.escape(self.p.lines_dir), '*.md')))
        return [self.p.config_path, self.p.script_path, self.p.file(LOG), *(self.p.file(n) for n in FILES), *notes]

    def version(self):
        """Changes whenever the script, the config or any state changes (the page polls this)."""
        parts = []
        for f in self.watched():
            try:
                parts.append(str(os.stat(f).st_mtime_ns))
            except FileNotFoundError:
                parts.append('-')
        return '.'.join(parts)

    # --- the log: who did what, when ------------------------------------------------------------------------------
    def log(self, who, what, **fields):
        """Add one event to log.jsonl. Only ever appended to; one line per event, written in one go."""
        event = {'time': time.strftime('%Y-%m-%dT%H:%M:%S'), 'who': who, 'what': what}
        event.update({k: v for k, v in fields.items() if v is not None})
        os.makedirs(self.p.out, exist_ok=True)
        with open(self.p.file(LOG), 'a', encoding='utf-8') as f:
            f.write(json.dumps(event, ensure_ascii=False) + '\n')
        self.p.changed()

    def history(self, line=None):
        """The events of the log, oldest first; with `line`, only those about that line."""
        try:
            with open(self.p.file(LOG), encoding='utf-8') as f:
                rows = f.read().splitlines()
        except FileNotFoundError:
            return []
        out = []
        for r in rows:
            try:
                e = json.loads(r)
            except ValueError:  # a line cut short by a crash: the rest is still good
                continue
            if line is None or e.get('line') == line:
                out.append(e)
        return out

    # --- writing ---------------------------------------------------------------------------------------------------
    def add_takes(self, records, who='config'):
        """Record takes that were just made: [(line, take, record)]. `record` carries its own `by`."""
        for line, name, rec in records:
            rec = {'by': who, **{k: v for k, v in rec.items() if k != 'file'}}
            _write(self._info(line, name), rec)
            self.log(rec['by'], 'take', line=line, take=name, parent=rec.get('parent'), why=rec.get('origin') or None)
        self.refresh(sorted({line for line, _, _ in records}))

    def region_note(self, line, name, created, change, who='you'):
        self.p.line(line)
        with self.p.locked():
            if line in ('.', '..') or name not in self.takes_of(line):
                raise SystemExit('Take not found.')
            path = self._info(line, name)
            rec = _read(path)
            if rec.get('created') != created:
                raise SystemExit('The recording has changed. Reload before adding notes.')
            regions = change_region(rec, change)
            _write(path, rec)
            self.log(who, 'region_note', line=line, take=name, count=len(regions))
            self.refresh([line])
        return regions

    def _take_path(self, line, name):
        """The .json of an existing take, refusing names that would lead outside the line's folder."""
        ok = all(isinstance(x, str) and SAFE_NAME.fullmatch(x) and x not in ('.', '..') for x in (line, name))
        if not ok or line.startswith('_nb_'):
            raise SystemExit('Take not found.')
        path = self._info(line, name)
        if not os.path.isfile(path):
            raise SystemExit('Take not found.')
        return path

    def add_critique(self, line, name, fields, who):
        """Add a structured critique (an agent's proposal, see make_critique) to a take. Returns the critique."""
        with self.p.locked():
            path = self._take_path(line, name)
            rec = _read(path)
            c = make_critique(fields, who, _duration(rec, self.p.file('audio', line, name + '.wav')))
            rec['critiques'] = [x for x in rec.get('critiques') or [] if isinstance(x, dict)] + [c]
            _write(path, rec)
            self.log(c['by'], 'critique', line=line, take=name, id=c['id'], summary=c['summary'])
        self.refresh([line])
        return c

    def update_critique_status(self, line, name, critique_id, status, who='you', created=None):
        """Mark a take's critique open, applied or dismissed. With `created`, refuse if the take was made again since.
        Returns {critique, critiques}."""
        with self.p.locked():
            path = self._take_path(line, name)
            rec = _read(path)
            if created is not None and rec.get('created') != created:
                raise SystemExit('The recording has changed. Reload before changing critiques.')
            res = set_critique_status(rec, critique_id, status, who)
            _write(path, rec)
            self.log(who, 'critique_status', line=line, take=name, id=critique_id, status=status)
        self.refresh([line])
        return res

    def add_measurements(self, found):
        """Add measurements to existing takes: {(line, take): {measure: value}}."""
        with self.p.locked():
            for (line, name), m in found.items():
                path = self._info(line, name)
                if os.path.exists(path):
                    rec = _read(path)
                    rec.update(m)
                    _write(path, rec)
        self.refresh(sorted({line for line, _ in found}))

    def rename_take(self, line, old, new, who='config', why=None):
        """Give a take another name, with its file, pick, note and hidden state; takes made from it follow."""
        if self.take(line, old) is None:
            raise SystemExit(f'no take "{old}" for line "{line}"')
        if self.take(line, new) is not None:
            raise SystemExit(f'line "{line}" already has a take "{new}"')
        with self.p.locked():
            wav = self.p.file('audio', line, old + '.wav')
            if os.path.exists(wav):
                os.replace(wav, self.p.file('audio', line, new + '.wav'))
            rec = _read(self._info(line, old))
            rec.setdefault('was', old)
            _write(self._info(line, new), rec)
            os.remove(self._info(line, old))
            for name in self.takes_of(line):
                path = self._info(line, name)
                other = _read(path)
                if other.get('parent') == old:
                    other['parent'] = new
                    _write(path, other)
        self.log(who, 'rename', line=line, take=new, was=old, why=why)
        if self.picks().get(line) == old:
            self.pick(line, new, who)
        note = self.notes().get(f'{line}/{old}')
        if note:
            self.note(line, old, '', who)
            self.note(line, new, note, who)
        if old in self.hidden().get(line, []):
            self.hide(line, old, False, who)
            self.hide(line, new, True, who)
        self.refresh([line])

    def pick(self, line, name, who='you'):
        """Pick a take for a line, or unpick with name=None."""

        def fn(n):
            before = n.get('pick') or None
            if before == (name or None):
                return
            self.log(who, 'pick' if name else 'unpick', line=line, take=name, before=before)
            n.set('pick', name or None)
            if n.get('status') != 'locked':
                n.set('status', 'picked' if name else ('proposed' if n.get('proposed') else 'draft'))

        self._edit(line, fn)

    def note(self, line, name, text, who='you'):
        """Set a take's note; an empty text removes it."""
        text = ' '.join((text or '').split())

        def fn(n):
            if n.notes().get(name, '') == text:
                return
            self.log(who, 'note', line=line, take=name, text=text)
            n.set_note(name, text)

        self._edit(line, fn)

    def hide(self, line, name, hidden=True, who='you'):
        """Put a take out of the way (it is kept), or bring it back. A picked take cannot be hidden."""

        def fn(n):
            h = [str(x) for x in _as_list(n.get('hidden'))]
            if hidden and n.get('pick') == name:
                raise SystemExit('this take is picked; pick another one before hiding it')
            if (name in h) == hidden:
                return
            self.log(who, 'hide' if hidden else 'show', line=line, take=name)
            n.set('hidden', sorted(set(h) | {name}) if hidden else [x for x in h if x != name])

        self._edit(line, fn)

    def message(self, sender, text, line=None, variant=None, answers=None, takes=None):
        """Add a message between the person listening and an assistant. Returns its id. A message from "you" stays
        open until it is answered (`answers` of a later message) or marked done."""
        text = (text or '').strip()
        if not text:
            raise SystemExit('empty message')

        with self.p.locked():  # the next id, and the event that takes it, in one go
            mid = max([e['id'] for e in self.history() if e.get('what') == 'message' and isinstance(e.get('id'), int)] + [0]) + 1
            self.log(
                sender,
                'message',
                id=mid,
                line=line,
                take=variant,
                text=text,
                takes=list(takes or []) or None,
                answers=sorted(answers) if answers else None,
            )
        if line:
            self.refresh([line])
        return mid

    def set_done(self, ids, done=True, who='you'):
        self.log(who, 'done' if done else 'reopen', ids=sorted(ids))


def _as_list(v):
    if v is None or v == '':
        return []
    return [v] if isinstance(v, (str, int, float)) else list(v)


def _event(e):
    """One event of the log as a line of a note's history."""
    who = e.get('who', '?')
    t, what = e.get('take'), e.get('what')
    q = lambda x: '"' + str(x)[:120] + '"'  # noqa: E731
    if what == 'take':
        return (
            f'{who} made {t}'
            + (f' from {e["parent"]}' if e.get('parent') else '')
            + (f' ({q(e["why"])})' if e.get('why') else '')
        )
    if what == 'region_note':
        return f'{who} updated region notes on {t}'
    if what == 'critique':
        return f'{who} critiqued {t}: {q(e.get("summary", ""))}'
    if what == 'critique_status':
        return f'{who} marked a critique on {t} {e.get("status")}'
    if what == 'rename':
        return f'{e.get("was")} kept as {t}' + (f': {e["why"]}' if e.get('why') else '')
    if what == 'pick':
        how = f', {e["how"]}' if e.get('how') else ''
        return f'{who} picked {t} (before: {e.get("before") or "none"}{how})'
    if what == 'unpick':
        return f'{who} cleared the pick (was {e.get("before")})'
    how = f' ({e["how"]})' if e.get('how') else ''
    if what == 'note':
        return (f'{who} noted on {t}: {q(e["text"])}' if e.get('text') else f'{who} removed the note on {t}') + how
    if what in ('hide', 'show'):
        return f'{who} {"hid" if what == "hide" else "brought back"} {t}' + how
    if what == 'message':
        return f'{who} wrote in the notebook: {q(e.get("text", ""))}'
    if what == 'script':
        op = e.get('op')
        if op == 'edit':
            return f'{who} changed the text: {q(e.get("before"))} → {q(e.get("text"))}'
        if op == 'add':
            return f'{who} added the line: {q(e.get("text"))}'
        if op == 'delete':
            return f'{who} deleted the line from the script'
        return f'{who} moved the line {"down" if (e.get("step") or 1) > 0 else "up"}'
    return f'{who} {what}' + (f' {t}' if t else '')
