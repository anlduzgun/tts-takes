"""The list of projects the home page shows, and what it shows about each.

The list is a small file you can edit, `~/.tts-takes/projects.toml` (TTS_TAKES_HOME): one path per project config. A
project is added when you use it (`tts-takes listen`, `generate`, `init`, ...) or from the home page. Taking a project
off the list never touches its files.
"""

import hashlib
import json
import os
import sys
import time

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from .specs import home

HEADER = """# Projects shown on the tts-takes home page (`tts-takes listen` outside a project, or http://localhost:8765/).
# A project is added when you use it. Remove a line to take it off the list; its files are not touched.
"""


def list_file():
    return os.path.join(home(), 'projects.toml')


def pid(config):
    """A short, stable id for a project, used in its page's address (/p/<id>/)."""
    return hashlib.sha1(os.path.abspath(config).encode()).hexdigest()[:10]


def load():
    try:
        with open(list_file(), 'rb') as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        return []
    except tomllib.TOMLDecodeError as e:
        raise SystemExit(f'{list_file()} is not valid TOML: {e}') from None
    out = []
    for p in data.get('projects', []):
        p = os.path.abspath(os.path.expanduser(p))
        if p not in out:
            out.append(p)
    return out


def _save(paths):
    os.makedirs(os.path.dirname(list_file()), exist_ok=True)
    body = HEADER + 'projects = [\n' + ''.join(f'  {json.dumps(p, ensure_ascii=False)},\n' for p in paths) + ']\n'
    tmp = list_file() + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(body)
    os.replace(tmp, list_file())


def config_of(path):
    """A project config from a path to it or to its folder."""
    path = os.path.abspath(os.path.expanduser(path))
    if os.path.isdir(path):
        path = os.path.join(path, 'tts-takes.toml')
    if not os.path.isfile(path):
        raise SystemExit(f'no tts-takes project at {path} (a folder with a tts-takes.toml, or the .toml itself)')
    return path


def add(path):
    """Put a project on the list (once). Returns its config path."""
    config = config_of(path)
    paths = load()
    if config not in paths:
        _save(paths + [config])
    return config


def remember(config):
    """Add a project that is being used, quietly: the list is a convenience, never a reason to fail."""
    try:
        add(config)
    except (OSError, SystemExit):
        pass


def remove(config_or_id):
    """Take a project off the list, by its config, its folder or its id. Its files are not touched."""
    paths = load()
    a = os.path.abspath(os.path.expanduser(config_or_id))
    names = {a, os.path.join(a, 'tts-takes.toml')}
    keep = [p for p in paths if p not in names and pid(p) != config_or_id]
    if keep == paths:
        raise SystemExit(f'not on the list: {config_or_id}')
    _save(keep)


def find(project_id):
    """The config of a listed project by its id, or None."""
    return next((p for p in load() if pid(p) == project_id), None)


def short(path):
    h = os.path.expanduser('~')
    return '~' + path[len(h) :] if path.startswith(h + os.sep) else path


def summary(config):
    """What the home page shows about a project: how far it is and what waits for whom."""
    from .project import Project, outdated
    from .store import FILES

    s = {'id': pid(config), 'config': config, 'folder': short(os.path.dirname(config)), 'title': None}
    if not os.path.exists(config):
        return {**s, 'error': 'not found: moved or deleted?'}
    try:
        p = Project(config)
    except (SystemExit, Exception) as e:  # a broken config or script, or an engine that is not installed
        return {**s, 'title': os.path.basename(os.path.dirname(config)), 'error': str(e)[:300]}
    st = p.store
    files, picks = st.takes(), st.picks()
    msgs = st.messages()
    mtimes = [os.path.getmtime(f) for f in (p.config_path, p.script_path, *(p.file(n) for n in FILES)) if os.path.exists(f)]
    last = msgs[-1] if msgs else None
    busy = p.load('.busy.json', None)
    return {
        **s,
        'title': p.cfg.get('title') or os.path.basename(p.root),
        'lines': len(p.lines),
        'picked': sum(1 for l in p.lines if picks.get(l['id']) in files.get(l['id'], {})),
        'no_takes': sum(1 for l in p.lines if not files.get(l['id'])),
        'changed': sum(1 for l in p.lines if any(outdated(l, files[l['id']][t]) for t in p.takes if t in files.get(l['id'], {}))),
        'takes': sum(len(v) for v in files.values()),
        'engines': sorted({t['engine'] for t in p.takes.values()}),
        'waiting_for_claude': len(st.messages(open_only=True)),
        'last_message': {'from': last['from'], 'text': last['text'][:160], 'time': last['time']} if last else None,
        'busy': busy,
        'updated': max(mtimes) if mtimes else None,
        'updated_text': time.strftime('%Y-%m-%d %H:%M', time.localtime(max(mtimes))) if mtimes else None,
    }


def create(folder, title=None, log=print):
    """A new project in `folder` from the example (config and script); files already there are left alone. The example
    takes of engines that are not installed are commented out. Returns the config path, added to the list."""
    from importlib import resources

    from .cli import _only_installed_takes

    folder = os.path.abspath(os.path.expanduser(folder))
    src = resources.files('tts_takes').joinpath('example')
    os.makedirs(folder, exist_ok=True)
    missing = []
    for name in ('tts-takes.toml', 'script.txt'):
        dst = os.path.join(folder, name)
        if os.path.exists(dst):
            log(f'exists, left alone: {dst}')
            continue
        text = src.joinpath(name).read_text(encoding='utf-8')
        if name == 'tts-takes.toml':
            text, missing = _only_installed_takes(text)
            if title:
                text = text.replace('title = "Example: starlight"', f'title = {json.dumps(title, ensure_ascii=False)}', 1)
        with open(dst, 'w', encoding='utf-8') as f:
            f.write(text)
        log(f'wrote {dst}')
    config = os.path.join(folder, 'tts-takes.toml')
    remember(config)
    return config, missing


def summaries():
    out = [summary(c) for c in load()]
    return sorted(out, key=lambda s: -(s.get('updated') or 0))
