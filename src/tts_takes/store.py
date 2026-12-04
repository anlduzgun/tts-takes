"""The one place a project's state is read and written: takes, picks, notes, hidden takes and messages.

The page, the MCP server, generation, export and the command line all go through `project.store`, never through the
files themselves, so the storage can change underneath them (design 2: readable files per line and take, and a log of
who did what) without touching any of them. Every write says who made it (`who`: "you", "config", "claude", ...).

The state lives in the project's `out` folder:

    audio/<line>/<take>.wav    a take
    audio/<line>/<take>.json   what it was made with and its measurements, next to it (engine, settings, seed, text,
                               created, dur, lufs, ...); written by tts-takes only
    log.jsonl                  every change, one JSON object per line, only ever added to: who did what, when
    picks.json                 {line: take}
    notes.json                 {"line/take": text}
    hidden.json                {line: [take, ...]}
    messages.json              [{id, from, text, line, variant, takes, answers, time, done}]

Projects made before this kept every take in one file, takes.json; it is split into the files next to the takes the
first time the project is opened, and kept as .tts-takes/old/takes.json.

Writes happen under the project's lock, so the page, Claude and the terminal never overwrite each other.
"""

import glob
import json
import os
import re
import time

FILES = ('picks.json', 'notes.json', 'messages.json', 'hidden.json')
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
        """Split a takes.json from before into a .json next to every take (once; the old file is kept aside)."""
        if self._converted:
            return
        self._converted = True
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
            os.makedirs(self.p.file('.tts-takes', 'old'), exist_ok=True)
            os.replace(old, self.p.file('.tts-takes', 'old', LEGACY_TAKES))
        self.log('tts-takes', 'convert', count=n, why='takes.json split into a .json next to every take')

    def takes(self):
        """{line: {take: record}} for every take that was made."""
        self._convert()
        out = {}
        for path in sorted(glob.glob(self.p.file('audio', '*', '*.json'))):
            line, name = os.path.basename(os.path.dirname(path)), os.path.basename(path)[:-5]
            try:
                out.setdefault(line, {})[name] = self._record(line, name, path)
            except (OSError, ValueError):  # half-written by a process that died: skip it
                continue
        return out

    def takes_of(self, line):
        self._convert()
        out = {}
        for path in sorted(glob.glob(self.p.file('audio', glob.escape(line), '*.json'))):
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

    def picks(self):
        return self.p.load('picks.json', {})

    def notes(self):
        """{"line/take": text}"""
        return self.p.load('notes.json', {})

    def hidden(self):
        """{line: [take, ...]}"""
        return self.p.load('hidden.json', {})

    def messages(self, open_only=False):
        msgs = self.p.load('messages.json', [])
        return [m for m in msgs if m['from'] == 'you' and not m['done']] if open_only else msgs

    def watched(self):
        """The files whose change means the state changed (every change through the store adds to the log)."""
        return [self.p.config_path, self.p.script_path, self.p.file(LOG), *(self.p.file(n) for n in FILES)]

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

    def add_measurements(self, found):
        """Add measurements to existing takes: {(line, take): {measure: value}}."""
        with self.p.locked():
            for (line, name), m in found.items():
                path = self._info(line, name)
                if os.path.exists(path):
                    rec = _read(path)
                    rec.update(m)
                    _write(path, rec)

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

    def pick(self, line, name, who='you'):
        """Pick a take for a line, or unpick with name=None."""

        def apply(picks):
            before = picks.get(line)
            if name:
                picks[line] = name
            else:
                picks.pop(line, None)
            return before

        before = self.p.update('picks.json', {}, apply)
        if before != name:
            self.log(who, 'pick' if name else 'unpick', line=line, take=name, before=before)

    def note(self, line, name, text, who='you'):
        """Set a take's note; an empty text removes it."""
        key, text = f'{line}/{name}', (text or '').strip()

        def apply(notes):
            before = notes.get(key)
            if text:
                notes[key] = text
            else:
                notes.pop(key, None)
            return before

        if self.p.update('notes.json', {}, apply) != (text or None):
            self.log(who, 'note', line=line, take=name, text=text)

    def hide(self, line, name, hidden=True, who='you'):
        """Put a take out of the way (it is kept), or bring it back. A picked take cannot be hidden."""
        if hidden and self.picks().get(line) == name:
            raise SystemExit('this take is picked; pick another one before hiding it')

        def apply(h):
            s = set(h.get(line, []))
            was = name in s
            (s.add if hidden else s.discard)(name)
            if s:
                h[line] = sorted(s)
            else:
                h.pop(line, None)
            return was

        if self.p.update('hidden.json', {}, apply) != hidden:
            self.log(who, 'hide' if hidden else 'show', line=line, take=name)

    def message(self, sender, text, line=None, variant=None, answers=None, takes=None):
        """Add a message between the person listening and an assistant. Returns its id. A message from "you" stays
        open until it is answered (`answers` of a later message) or marked done."""
        text = (text or '').strip()
        if not text:
            raise SystemExit('empty message')

        def apply(msgs):
            mid = max([m['id'] for m in msgs] + [0]) + 1
            msgs.append(
                {
                    'id': mid,
                    'from': sender,
                    'text': text,
                    'line': line,
                    'variant': variant,
                    'takes': list(takes or []),
                    'answers': sorted(answers or []),
                    'time': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'done': sender != 'you',
                }
            )
            for m in msgs:
                if answers and m['id'] in answers:
                    m['done'] = True
            return mid

        mid = self.p.update('messages.json', [], apply)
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
        return mid

    def set_done(self, ids, done=True, who='you'):
        def apply(msgs):
            for m in msgs:
                if m['id'] in ids:
                    m['done'] = done

        self.p.update('messages.json', [], apply)
        self.log(who, 'done' if done else 'reopen', ids=sorted(ids))
