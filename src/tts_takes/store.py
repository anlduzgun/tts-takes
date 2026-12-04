"""The one place a project's state is read and written: takes, picks, notes, hidden takes and messages.

The page, the MCP server, generation, export and the command line all go through `project.store`, never through the
files themselves, so the storage can change underneath them (design 2: readable files per line and take, and a log of
who did what) without touching any of them. Every write says who made it (`who`: "you", "config", "claude", ...).

Today the state lives in JSON files in the project's `out` folder:

    takes.json     {line: {take: {engine, settings, seed, text, file, created, dur, lufs, ...}}}
    picks.json     {line: take}
    notes.json     {"line/take": text}
    hidden.json    {line: [take, ...]}
    messages.json  [{id, from, text, line, variant, takes, answers, time, done}]

Writes happen under the project's lock, so the page, Claude and the terminal never overwrite each other.
"""

import time

FILES = ('takes.json', 'picks.json', 'notes.json', 'messages.json', 'hidden.json')


class Store:
    def __init__(self, project):
        self.p = project

    # --- reading ---------------------------------------------------------------------------------------------------
    def takes(self):
        """{line: {take: record}} for every take that was made."""
        return self.p.load('takes.json', {})

    def takes_of(self, line):
        return self.takes().get(line, {})

    def take(self, line, name):
        return self.takes_of(line).get(name)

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

    def version(self):
        """Changes whenever the script, the config or any state changes (the page polls this)."""
        import os

        parts = []
        for f in (self.p.config_path, self.p.script_path, *(self.p.file(n) for n in FILES)):
            try:
                parts.append(str(os.stat(f).st_mtime_ns))
            except FileNotFoundError:
                parts.append('-')
        return '.'.join(parts)

    # --- writing ---------------------------------------------------------------------------------------------------
    def add_takes(self, records, who='config'):
        """Record takes that were just made: [(line, take, record)]. `record` carries its own `by`."""

        def apply(state):
            for line, name, rec in records:
                state.setdefault(line, {})[name] = {'by': who, **rec}

        self.p.update('takes.json', {}, apply)

    def add_measurements(self, found):
        """Add measurements to existing takes: {(line, take): {measure: value}}."""

        def apply(state):
            for (line, name), m in found.items():
                if name in state.get(line, {}):
                    state[line][name].update(m)

        self.p.update('takes.json', {}, apply)

    def rename_take(self, line, old, new, who='config'):
        """Give a take another name, with its file, pick, note and hidden state; takes made from it follow."""
        import os

        rec = self.take(line, old)
        if rec is None:
            raise SystemExit(f'no take "{old}" for line "{line}"')
        if self.take(line, new) is not None:
            raise SystemExit(f'line "{line}" already has a take "{new}"')
        src = self.p.file(rec['file'])
        dst = os.path.join(os.path.dirname(src), new + '.wav')
        if os.path.exists(src):
            os.replace(src, dst)

        def takes(state):
            r = state[line].pop(old)
            r['file'] = os.path.relpath(dst, self.p.out)
            r.setdefault('was', old)
            state[line][new] = r
            for other in state[line].values():
                if other.get('parent') == old:
                    other['parent'] = new

        self.p.update('takes.json', {}, takes)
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
            if name:
                picks[line] = name
            else:
                picks.pop(line, None)

        self.p.update('picks.json', {}, apply)

    def note(self, line, name, text, who='you'):
        """Set a take's note; an empty text removes it."""
        key, text = f'{line}/{name}', (text or '').strip()

        def apply(notes):
            if text:
                notes[key] = text
            else:
                notes.pop(key, None)

        self.p.update('notes.json', {}, apply)

    def hide(self, line, name, hidden=True, who='you'):
        """Put a take out of the way (it is kept), or bring it back. A picked take cannot be hidden."""
        if hidden and self.picks().get(line) == name:
            raise SystemExit('this take is picked; pick another one before hiding it')

        def apply(h):
            s = set(h.get(line, []))
            (s.add if hidden else s.discard)(name)
            if s:
                h[line] = sorted(s)
            else:
                h.pop(line, None)

        self.p.update('hidden.json', {}, apply)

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

        return self.p.update('messages.json', [], apply)

    def set_done(self, ids, done=True, who='you'):
        def apply(msgs):
            for m in msgs:
                if m['id'] in ids:
                    m['done'] = done

        self.p.update('messages.json', [], apply)
