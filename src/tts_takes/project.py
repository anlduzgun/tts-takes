"""The project: a TOML config, the script it points to, and the session folder where takes, picks and notes live.

Script format (plain text, UTF-8), one line of narration per line of the file:

    # a comment
    You step outside in the morning.
    [sun] The Sun is warm on your [[face]].        | max 2.8

- `[id]` at the start names the line (otherwise lines are numbered 01, 02, ...). Ids become the exported file names.
- `[[word]]` marks the word to lean on. It is shown on the page and removed before speaking.
- `| max 2.8` is the most seconds the line may take (a slot in a video); longer takes are flagged.
"""

import json
import os
import re
import sys

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from .engines import engine_class

ID = re.compile(r'^\[(?!\[)([A-Za-z0-9_.-]+)\]\s+')
MAX = re.compile(r'\s*\|\s*max\s+([\d.]+)\s*s?\s*$', re.I)


def parse_script(text):
    raw = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith('#'):
            continue
        mx = None
        m = MAX.search(s)
        if m:
            mx, s = float(m.group(1)), s[: m.start()].rstrip()
        m = ID.match(s)
        lid = None
        if m:
            lid, s = m.group(1), s[m.end() :]
        raw.append([lid, s, mx])
    width = max(2, len(str(len(raw))))
    lines, seen = [], set()
    for i, (lid, s, mx) in enumerate(raw):
        lid = lid or str(i + 1).zfill(width)
        if lid in seen:
            raise SystemExit(f'line id "{lid}" is used twice in the script')
        seen.add(lid)
        lines.append({'id': lid, 'text': s, 'max': mx})
    return lines


def spoken(text, pronounce):
    t = text.replace('[[', '').replace(']]', '')
    for k, v in pronounce.items():
        t = re.sub(r'(?<!\w)' + re.escape(k) + r'(?!\w)', v, t)
    return t


class Project:
    def __init__(self, config_path):
        self.config_path = os.path.abspath(config_path)
        self.root = os.path.dirname(self.config_path)
        with open(self.config_path, 'rb') as f:
            self.cfg = tomllib.load(f)
        c = self.cfg
        self.script_path = self.path(c.get('script', 'script.txt'))
        self.out = self.path(c.get('out', 'takes'))
        self.target_lufs = float(c.get('target_lufs', -18.0))
        self.pronounce = c.get('pronounce', {})
        self.engine_opts = c.get('engines', {})
        with open(self.script_path, encoding='utf-8') as f:
            self.lines = parse_script(f.read())
        for l in self.lines:
            l['spoken'] = spoken(l['text'], self.pronounce)
            l['marks'] = [spoken(m, self.pronounce) for m in re.findall(r'\[\[(.+?)\]\]', l['text'])]
        self.takes = self._takes(c.get('takes', []))

    def path(self, p):
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(self.root, os.path.expanduser(p)))

    def _takes(self, specs):
        if not specs:
            raise SystemExit('the config has no [[takes]]')
        out = {}
        for sp in specs:
            sp = dict(sp)
            name, eng = sp.pop('name', None), sp.pop('engine', None)
            if not name or not eng:
                raise SystemExit('every [[takes]] entry needs a name and an engine')
            if not re.fullmatch(r'[A-Za-z0-9_.-]+', name):
                raise SystemExit(f'take name "{name}": use letters, digits, - _ . only')
            cls = engine_class(eng)
            seeds = sp.pop('seeds', None) or [sp.pop('seed', 7)]
            sp.pop('seed', None)
            note = sp.pop('note', '')
            emphasis = sp.pop('emphasis', {})
            unknown = set(sp) - set(cls.settings)
            if unknown:
                raise SystemExit(
                    f'take "{name}": {eng} has no setting {", ".join(sorted(unknown))} (it has: {", ".join(cls.settings)})'
                )
            settings = {**cls.settings, **sp}
            for seed in seeds:
                n = name if len(seeds) == 1 else f'{name}-s{seed}'
                if n in out:
                    raise SystemExit(f'take name "{n}" is used twice')
                out[n] = {'name': n, 'engine': eng, 'settings': settings, 'seed': int(seed), 'note': note, 'emphasis': emphasis}
        return out

    # --- session state on disk -------------------------------------------------------------------------------------
    def file(self, *p):
        return os.path.join(self.out, *p)

    def load(self, name, default):
        try:
            with open(self.file(name), encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return default

    def update(self, name, default, fn):
        """Read, change and write one state file under a lock, so the page and Claude never overwrite each other."""
        import fcntl

        os.makedirs(self.out, exist_ok=True)
        with open(self.file('.lock'), 'w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = self.load(name, default)
            result = fn(data)
            self.save(name, data)
            return result

    def line(self, line_id):
        l = next((l for l in self.lines if l['id'] == line_id), None)
        if l is None:
            raise SystemExit(f'no line "{line_id}" in the script')
        return l

    def version(self):
        """Changes whenever the script, the config or any state file changes (the page polls this)."""
        parts = []
        for f in (
            self.config_path,
            self.script_path,
            *(self.file(n) for n in ('takes.json', 'picks.json', 'notes.json', 'messages.json', 'hidden.json')),
        ):
            try:
                parts.append(str(os.stat(f).st_mtime_ns))
            except FileNotFoundError:
                parts.append('-')
        return '.'.join(parts)

    def save(self, name, data):
        os.makedirs(self.out, exist_ok=True)
        tmp = self.file(name + '.tmp')
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.file(name))
