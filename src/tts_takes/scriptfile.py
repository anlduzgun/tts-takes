"""Changing the script file from the page: edit, add, delete and move lines, keeping everything else as it was.

Comments, blank lines and the way other lines are written stay untouched. A line is found by its id. Before a line is
added, deleted or moved, lines without an `[id]` get their number written out (`[03] ...`), because their numbers come
from their position: without that, the takes of every later line would end up under another line.

The file is replaced in one step (written next to it, then renamed), under the project's lock.
"""

import os
import re

from .project import ID, MAX

ID_CHARS = re.compile(r'[A-Za-z0-9_.-]+')


def _rows(text):
    """The file as rows, with the id, text and max of every narration line, in the same order parse_script reads."""
    rows = []
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith('#'):
            rows.append({'raw': raw, 'line': False})
            continue
        mx = None
        m = MAX.search(s)
        if m:
            mx, s = m.group(1), s[: m.start()].rstrip()
        m = ID.match(s)
        lid = None
        if m:
            lid, s = m.group(1), s[m.end() :]
        indent = raw[: len(raw) - len(raw.lstrip())]
        rows.append({'raw': raw, 'line': True, 'id': lid, 'text': s, 'max': mx, 'explicit': lid is not None, 'indent': indent})
    lines = [r for r in rows if r['line']]
    width = max(2, len(str(len(lines))))
    for i, r in enumerate(lines):
        r['id'] = r['id'] or str(i + 1).zfill(width)
    return rows


def _write_row(r):
    s = f'[{r["id"]}] ' if r['explicit'] else r.get('indent', '')  # a line without an id keeps its indent
    s += r['text']
    if r['max'] is not None:
        s += f'    | max {r["max"]}'
    return s


def _clean_text(text):
    text = ' '.join((text or '').split())  # one line of narration: no line breaks
    if not text:
        raise SystemExit('the text is empty (to remove the line, delete it)')
    if text.startswith('#'):
        raise SystemExit('a line cannot start with # (that makes it a comment)')
    if ID.match(text):
        raise SystemExit('a line cannot start with [name] (that is how a line is named)')
    if MAX.search(text):
        raise SystemExit('put the most seconds in the max field, not in the text')
    return text


def _clean_max(mx):
    if mx in (None, ''):
        return None
    try:
        v = float(mx)
    except (TypeError, ValueError):
        raise SystemExit(f'max must be a number of seconds, not "{mx}"') from None
    if v <= 0:
        raise SystemExit('max must be more than 0 seconds')
    return f'{v:g}'


class Script:
    """One change to the script file. Use as `with Script(project) as s: s.edit(...)`; it is written on leaving."""

    def __init__(self, project):
        self.p = project
        self.path = project.script_path

    def __enter__(self):
        self._lock = self.p.locked()
        self._lock.__enter__()
        if os.path.exists(self.path):
            with open(self.path, encoding='utf-8', newline='') as f:
                self.original = f.read()
        else:
            self.original = ''
        self.nl = '\r\n' if '\r\n' in self.original else '\n'
        self.rows = _rows(self.original)
        return self

    def __exit__(self, kind, *a):
        try:
            if kind is None:
                text = self.nl.join(r['raw'] for r in self.rows)
                if self.original.endswith(('\n', '\r')) or not self.original:
                    text += self.nl
                if text != self.original:
                    tmp = self.path + '.tmp'
                    with open(tmp, 'w', encoding='utf-8', newline='') as f:
                        f.write(text)
                    os.replace(tmp, self.path)
        finally:
            self._lock.__exit__(kind, *a)

    # --- finding ---------------------------------------------------------------------------------------------------
    def lines(self):
        return [r for r in self.rows if r['line']]

    def _find(self, line_id):
        r = next((r for r in self.lines() if r['id'] == line_id), None)
        if r is None:
            raise SystemExit(f'no line "{line_id}" in the script (was it changed meanwhile? reload the page)')
        return r

    def _explicit(self):
        """Write out every line's number, so adding, deleting or moving a line keeps every id where it was."""
        for r in self.lines():
            if not r['explicit']:
                r['explicit'] = True
                r['raw'] = _write_row(r)

    def _set(self, r, **kw):
        r.update(kw)
        r['raw'] = _write_row(r)

    # --- changing --------------------------------------------------------------------------------------------------
    def edit(self, line_id, text, mx='keep'):
        r = self._find(line_id)
        self._set(r, text=_clean_text(text), max=r['max'] if mx == 'keep' else _clean_max(mx))
        return line_id

    def add(self, text, after=None, line_id=None, mx=None):
        """Add a line after the line `after` (at the end without one). Its id is `line_id`, or the line before's id
        with -2, -3, ... (`05-2`); at the end, one more than the highest number."""
        text, mx = _clean_text(text), _clean_max(mx)
        self._explicit()
        lines = self.lines()
        ids = {r['id'] for r in lines}
        if line_id:
            if not ID_CHARS.fullmatch(line_id):
                raise SystemExit(f'line id "{line_id}": use letters, digits, - _ . only')
            if line_id in ids:
                raise SystemExit(f'line id "{line_id}" is already used')
        elif after:
            stem, k = re.sub(r'-\d+$', '', after), 2
            while f'{stem}-{k}' in ids:
                k += 1
            line_id = f'{stem}-{k}'
        else:  # one more than the highest number
            nums = [r['id'] for r in lines if r['id'].isdigit()]
            k, width = max([int(n) for n in nums] + [0]) + 1, max([2] + [len(n) for n in nums])
            while str(k).zfill(width) in ids:
                k += 1
            line_id = str(k).zfill(width)
        new = {'line': True, 'id': line_id, 'text': text, 'max': mx, 'explicit': True}
        new['raw'] = _write_row(new)
        if after:
            self.rows.insert(self.rows.index(self._find(after)) + 1, new)
        else:
            self.rows.append(new)
        return line_id

    def delete(self, line_id):
        """Remove a line from the script. Its takes stay in the takes folder (a line added again with the same id
        gets them back)."""
        r = self._find(line_id)
        self._explicit()
        self.rows.remove(r)
        return line_id

    def move(self, line_id, by):
        """Move a line one place up (by=-1) or down (by=1), past the next line; comments stay where they are."""
        r = self._find(line_id)
        self._explicit()
        lines = self.lines()
        i = lines.index(r)
        j = i + (1 if by > 0 else -1)
        if not 0 <= j < len(lines):
            raise SystemExit('the line is already ' + ('last' if by > 0 else 'first'))
        a, b = self.rows.index(r), self.rows.index(lines[j])
        self.rows[a], self.rows[b] = self.rows[b], self.rows[a]
        return line_id


def change(project, op, **kw):
    """One change from the page: op is edit, add, delete or move. Refused when the config says the script is written
    by something else (`edit_script = false`)."""
    if not editable(project):
        raise SystemExit('this script is not edited here (edit_script = false in the config): it is made from another file')
    if op not in ('edit', 'add', 'delete', 'move'):
        raise SystemExit(f'unknown script change "{op}"')
    before = {l['id']: l['text'] for l in project.lines}
    with Script(project) as s:
        if op == 'edit':
            lid = s.edit(kw['line'], kw.get('text'), kw.get('max', 'keep'))
        elif op == 'add':
            lid = s.add(kw.get('text'), after=kw.get('after'), line_id=kw.get('id'), mx=kw.get('max'))
        elif op == 'delete':
            lid = s.delete(kw['line'])
        else:
            lid = s.move(kw['line'], int(kw.get('by', 1)))
        after = next((r['text'] for r in s.lines() if r['id'] == lid), None)
    project.store.log(
        kw.get('who', 'you'),
        'script',
        op=op,
        line=lid,
        text=after if op in ('edit', 'add') else None,
        before=before.get(lid) if op in ('edit', 'delete') else None,
        step=kw.get('by') if op == 'move' else None,
    )
    if op != 'move':  # the line's note shows its text (or that it left the script)
        from .project import Project

        Project(project.config_path).store.refresh([lid])
    return lid


def editable(project):
    return bool(project.cfg.get('edit_script', True))
