"""The project: a TOML config, the script it points to, and the session folder where takes, picks and notes live.

Script format (plain text, UTF-8), one line of narration per line of the file:

    # a comment
    You step outside in the morning.
    [sun] The Sun is warm on your [[face]].        | max 2.8

- `[id]` at the start names the line (otherwise lines are numbered 01, 02, ...). Ids become the exported file names.
- `[[word]]` marks the word to lean on. It is shown on the page and removed before speaking.
- `| max 2.8` is the most seconds the line may take (a slot in a video); longer takes are flagged.
"""

import contextlib
import json
import os
import re
import sys
import threading

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from .platform_io import exclusive_lock, read_text, replace_file, temp_path
from .specs import find

_held = threading.local()  # project locks this thread holds

#: Engine options a project file may not set. `python` names a program to run and `model_dir` a folder of model files
#: that are loaded without being checked: a project someone sends you could bring both along. They describe this
#: computer, not the project, so they are set on it instead (see machine_setting) and never read from a project file.
MACHINE_ONLY = ('python', 'model_dir')


def env_name(engine):
    """The engine's name as it appears in environment variables: TTS_TAKES_<this>_PYTHON, TTS_TAKES_<this>_DIR."""
    return re.sub(r'[^A-Za-z0-9]', '_', engine).upper()


def machine_setting(engine, option):
    """Where this computer sets what a project file may not (MACHINE_ONLY)."""
    if option == 'python':
        return f'TTS_TAKES_{env_name(engine)}_PYTHON=/path/to/python'
    return f'TTS_TAKES_{env_name(engine)}_DIR=/path/to/models (or the models folder in Studio Settings)'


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


def outdated(line, rec):
    """Whether a take was made from an older text of the line (the script changed since). Takes made before the
    script text was recorded with them (line_text) are judged by what can still be told."""
    t = rec.get('line_text') or (None if rec.get('parent') else rec.get('source_text'))
    if t is not None:
        return t != line['text']
    return not rec.get('parent') and not rec.get('source_text') and rec.get('text') != line.get('spoken')


class Project:
    def __init__(self, config_path):
        self.config_path = os.path.abspath(config_path)
        self.root = os.path.dirname(self.config_path)
        with open(self.config_path, 'rb') as f:
            self.cfg = tomllib.load(f)
        c = self.cfg
        self.script_path = self.path(c.get('script', 'script.txt'))
        self.out = self.path(c.get('out', 'takes'))
        self.lines_dir = self.path(c.get('lines', 'lines'))  # a note per line: pick, state, notes (linenotes.py)
        self.notebooks_dir = self.path(c.get('notebooks', 'notebooks'))
        self.export_dir = self.path(c['export_dir']) if c.get('export_dir') else self.file('export')
        self.target_lufs = float(c.get('target_lufs', -18.0))
        self.pronounce = c.get('pronounce', {})
        self.engine_opts, self.refused_opts = {}, {}
        engines = c.get('engines', {})
        for name, opts in engines.items() if isinstance(engines, dict) else ():
            opts = dict(opts) if isinstance(opts, dict) else {}
            refused = [k for k in MACHINE_ONLY if opts.pop(k, None) not in (None, '')]
            self.engine_opts[name] = opts
            if refused:
                self.refused_opts[name] = refused
        if os.path.exists(self.script_path):
            with open(self.script_path, encoding='utf-8') as f:
                self.lines = parse_script(f.read())
        else:
            self.lines = []
        for l in self.lines:
            l['spoken'] = spoken(l['text'], self.pronounce)
            l['marks'] = [spoken(m, self.pronounce) for m in re.findall(r'\[\[(.+?)\]\]', l['text'])]
        takes = c.get('takes', [])
        self.engine_classes = frozenset(t['engine'] for t in takes if isinstance(t.get('engine'), str) and ':' in t['engine'])
        self.takes = self._takes(takes)

    def check_engine_opts(self, engine):
        """Refuse to start an engine whose [engines.<engine>] in this project file sets what only this computer may
        (MACHINE_ONLY): the project still opens, and its takes still play."""
        refused = self.refused_opts.get(engine)
        if refused:
            where = '; '.join(machine_setting(engine, k) for k in refused)
            raise SystemExit(
                f'{os.path.basename(self.config_path)}: [engines.{engine}] sets {" and ".join(refused)}, which a project '
                'file may not: it could make tts-takes run a program, or load model files without checking them, that '
                f'came with the project. Remove {"them" if len(refused) > 1 else "it"} there and set it on this computer '
                f'instead: {where}'
            )

    def path(self, p):
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(self.root, os.path.expanduser(p)))

    def _takes(self, specs):
        if not specs:
            return {}
        out = {}
        for sp in specs:
            sp = dict(sp)
            name, eng = sp.pop('name', None), sp.pop('engine', None)
            if not name or not eng:
                raise SystemExit('every [[takes]] entry needs a name and an engine')
            if not re.fullmatch(r'[A-Za-z0-9_.-]+', name):
                raise SystemExit(f'take name "{name}": use letters, digits, - _ . only')
            defaults = find(eng, project=self).defaults
            seeds = sp.pop('seeds', None) or [sp.pop('seed', 7)]
            sp.pop('seed', None)
            note = sp.pop('note', '')
            emphasis = sp.pop('emphasis', {})
            unknown = set(sp) - set(defaults)
            if unknown:
                raise SystemExit(
                    f'take "{name}": {eng} has no setting {", ".join(sorted(unknown))} (it has: {", ".join(defaults)})'
                )
            settings = {**defaults, **sp}
            for seed in seeds:
                n = name if len(seeds) == 1 else f'{name}-s{seed}'
                if n in out:
                    raise SystemExit(f'take name "{n}" is used twice')
                out[n] = {'name': n, 'engine': eng, 'settings': settings, 'seed': int(seed), 'note': note, 'emphasis': emphasis}
        return out

    # --- files in the out folder (store.py decides which hold what) -------------------------------------------------
    def file(self, *p):
        return os.path.join(self.out, *p)

    def load(self, name, default):
        try:
            return json.loads(read_text(self.file(name)))
        except FileNotFoundError:
            return default

    @contextlib.contextmanager
    def locked(self):
        """The project's lock: one change at a time, from the page, Claude or the terminal. Taking it again inside
        it (in the same thread) is fine."""
        held = _held.__dict__.setdefault('paths', {})
        key = self.file('.lock')
        if held.get(key):
            held[key] += 1
            try:
                yield
            finally:
                held[key] -= 1
            return
        try:
            with exclusive_lock(key):
                held[key] = 1
                try:
                    yield
                finally:
                    held[key] = 0
        finally:
            due = _held.__dict__.setdefault('due', set())
            if key in due:
                due.discard(key)
                self.write_vault_note()

    def changed(self):
        """Something in the project changed (an event went into the log): write the vault note, if the config names
        one (vaultnote.py), now, or once the change that holds the project's lock is done."""
        if not self.cfg.get('vault_note'):
            return
        key = self.file('.lock')
        if _held.__dict__.setdefault('paths', {}).get(key):
            _held.__dict__.setdefault('due', set()).add(key)
        else:
            self.write_vault_note()

    def write_vault_note(self):
        if getattr(_held, 'writing', False):  # reading the state to write it may log a hand edit: that is in it already
            return
        _held.writing = True
        try:
            from .vaultnote import write

            return write(Project(self.config_path))  # read again: the script or the config may have changed
        except Exception as e:  # the note is a view; a vault that cannot be written must not stop the change itself
            print(f'tts-takes: could not write the vault note: {e}', file=sys.stderr)
        finally:
            _held.writing = False

    def update(self, name, default, fn):
        """Read, change and write one state file under a lock, so the page and Claude never overwrite each other."""
        with self.locked():
            data = self.load(name, default)
            result = fn(data)
            self.save(name, data)
            return result

    def line(self, line_id):
        l = next((l for l in self.lines if l['id'] == line_id), None)
        if l is None:
            raise SystemExit(f'no line "{line_id}" in the script')
        return l

    @property
    def store(self):
        """Takes, picks, notes, hidden takes and messages: read and write them only through this (see store.py)."""
        from .store import Store

        return Store(self)

    def version(self):
        """Changes whenever the script, the config or any state changes (the page polls this)."""
        return self.store.version()

    def save(self, name, data):
        os.makedirs(self.out, exist_ok=True)
        dst = self.file(name)
        tmp = temp_path(dst)
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
        replace_file(tmp, dst)
