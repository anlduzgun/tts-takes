"""`tts-takes engine add | remove | update`: engines installed under ~/.tts-takes (TTS_TAKES_HOME), each in its own
environment, made with uv.

    ~/.tts-takes/engines/<name>/engine.toml   the description (copied from the catalog or your folder; yours to edit)
    ~/.tts-takes/engines/<name>/adapter.py    the adapter it names
    ~/.tts-takes/engines/<name>/venv/         its Python environment: tts-takes-engine + the engine's packages

Model files are not kept here: they go to the central model store (~/.tts-takes/models/<name>, see
specs.models_root), and downloads from before it stay in the caches the description names (~/.cache/...), so removing
an engine does not delete gigabytes you may want again (the page's "remove with weights" does that on purpose).
"""

import os
import shutil
import subprocess
import sys

from .engine_client import local_env
from .specs import catalog_folder, find, home, known, read

IGNORE = shutil.ignore_patterns('venv', '__pycache__', '*.pyc', '.git')


def engine_dir(name):
    return os.path.join(home(), 'engines', name)


def venv_python(name):
    """The Python of an engine added with `engine add`, or None."""
    d = os.path.join(engine_dir(name), 'venv')
    for py in (os.path.join(d, 'bin', 'python'), os.path.join(d, 'Scripts', 'python.exe')):
        if os.path.exists(py):
            return py
    return None


def _uv():
    uv = shutil.which('uv')
    if not uv:
        raise SystemExit('tts-takes needs uv to make engine environments: https://docs.astral.sh/uv/ (e.g. `brew install uv`)')
    return uv


def _run(cmd):
    """Run a command, its output going to the terminal. Tests replace this."""
    print('  $ ' + ' '.join(cmd), flush=True)
    if subprocess.call(cmd, env=local_env()) != 0:
        raise SystemExit(f'failed: {" ".join(cmd)}')


def engine_source():
    """The tts-takes-engine project to install into engine environments (engine/ in this repository)."""
    import tts_takes_engine

    d = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(tts_takes_engine.__file__))))
    pp = os.path.join(d, 'pyproject.toml')
    if os.path.exists(pp) and 'name = "tts-takes-engine"' in open(pp, encoding='utf-8').read():
        return d
    raise SystemExit(
        'cannot find the tts-takes-engine project to install into the engine environment; '
        'install tts-takes from a checkout (uv pip install -e .)'
    )


def _source(what):
    """(folder, label) for a catalog name or a folder with an engine.toml."""
    if os.path.isdir(what) and os.path.exists(os.path.join(what, 'engine.toml')):
        return os.path.abspath(what), what
    if catalog_folder(what):
        return catalog_folder(what), f'the catalog ({what})'
    raise SystemExit(
        f'"{what}" is neither an engine in the catalog ({", ".join(_catalog_names())}) nor a folder with an engine.toml'
    )


def _catalog_names():
    return [n for n in known() if catalog_folder(n)]


def _yes(question, yes):
    if yes or os.environ.get('TTS_TAKES_YES') == '1':
        return True
    if not sys.stdin or not sys.stdin.isatty():
        raise SystemExit(question + '\nNot a terminal: run it in a terminal, or add --yes.')
    return input(question + ' [y/N] ').strip().lower() in ('y', 'yes')


def _summary(spec, target):
    rt, m = spec.runtime, spec.models
    sizes = [f'{f["file"]} ({f.get("size", "?")})' for f in spec.model_files()]
    if m.get('hf_repo'):
        sizes.append(f'{m["hf_repo"]} on Hugging Face ({m.get("size", "?")})')
    print(f'{spec.title}  [{spec.name}]')
    if spec.about:
        print(f'  {spec.about}')
    print(f'  licence:  {spec.data.get("license", "not stated")}')
    print(
        f'  installs: Python {rt.get("python", "3.11")} with {", ".join(rt.get("packages", [])) or "no packages"} into {target}'
        + (' (the exact versions of its lock file, each checked against its SHA-256)' if rt.get('lock') else '')
    )
    if sizes:
        print(f'  models:   {"; ".join(sizes)}; downloaded on first use, after asking')


def lock_file(spec):
    """The engine's lock file (`[runtime] lock`, in its own folder), or None for an engine that has none."""
    lock = spec.runtime.get('lock')
    if not lock:
        return None
    if os.path.isabs(lock) or os.path.normpath(lock).startswith('..'):
        raise SystemExit(f'{spec.name}: [runtime] lock must name a file in the engine folder, not {lock}')
    path = os.path.join(spec.folder or '', lock)
    if not os.path.isfile(path):
        raise SystemExit(f'{spec.name}: its lock file {path} is missing; reinstall the engine (`tts-takes engine update`)')
    return path


def install_commands(uv, py, spec, upgrade=False):
    """How an engine's environment gets its packages. With a lock file: exactly the versions it names, every file
    checked against its SHA-256 and none built from source (so no package's build script runs), and whatever else was
    in the environment (an older version's leftovers) taken out; then tts-takes-engine from this checkout, built with
    the setuptools the lock pinned. An engine without a lock (one you wrote) gets its `packages` as they resolve today."""
    lock = lock_file(spec)
    if lock:
        return [
            [uv, 'pip', 'sync', '--python', py, '--require-hashes', '--only-binary', ':all:', lock],
            [uv, 'pip', 'install', '--python', py, '--no-deps', '--no-build-isolation', '-e', engine_source()],
        ]
    packages = spec.runtime.get('packages', [])
    return [[uv, 'pip', 'install', '--python', py, *(['--upgrade'] if upgrade else []), '-e', engine_source(), *packages]]


def _install(target, spec):
    uv = _uv()
    rt = spec.runtime
    if rt.get('kind', 'python') != 'python':
        raise SystemExit(f'{spec.name}: only engines with [runtime] kind = "python" can be added for now')
    venv = os.path.join(target, 'venv')
    _run([uv, 'venv', '--quiet', '--allow-existing', '--python', str(rt.get('python', '3.11')), venv])
    py = venv_python(spec.name) or os.path.join(venv, 'bin', 'python')
    for cmd in install_commands(uv, py, read(target)):
        _run(cmd)


def add(what, yes=False):
    folder, label = _source(what)
    spec = read(folder)
    target = engine_dir(spec.name)
    if os.path.exists(os.path.join(target, 'engine.toml')):
        raise SystemExit(f'{spec.name} is already added ({target}); `tts-takes engine update {spec.name}` reinstalls it')
    _summary(spec, target)
    if not _yes(f'Add {spec.name} from {label}?', yes):
        raise SystemExit('nothing added')
    shutil.copytree(folder, target, ignore=IGNORE, dirs_exist_ok=True)
    try:
        _install(target, spec)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    _forget()
    print(f'added {spec.name}. Use it in a take with engine = "{spec.name}"; `tts-takes doctor` checks it.')
    return target


def _forget():
    from . import specs

    specs._cache.clear()


def remove(name, yes=False):
    target = engine_dir(name)
    if not os.path.exists(os.path.join(target, 'engine.toml')):
        raise SystemExit(f'{name} was not added with `tts-takes engine add` (nothing in {target})')
    if not _yes(f'Remove {name} and its environment ({target})? Its model files stay where they are.', yes):
        raise SystemExit('nothing removed')
    from .engine_client import stop

    stop(name)
    shutil.rmtree(target)
    _forget()
    print(f'removed {name}')


def update(name, yes=False):
    """Refresh an added engine: its description and adapter from where they came from (the catalog), and its
    environment (the engine's packages upgraded, tts-takes-engine reinstalled)."""
    target = engine_dir(name)
    if not os.path.exists(os.path.join(target, 'engine.toml')):
        raise SystemExit(f'{name} was not added yet: `tts-takes engine add {name}`')
    src = catalog_folder(name)
    changed = []
    if src:
        for f in sorted(os.listdir(src)):
            a, b = os.path.join(src, f), os.path.join(target, f)
            if os.path.isfile(a) and (not os.path.exists(b) or open(a, 'rb').read() != open(b, 'rb').read()):
                changed.append(f)
    print(f'{name}: ' + (f'newer {", ".join(changed)} in the catalog' if changed else 'description and adapter up to date'))
    question = f'Update {name}? Its packages are upgraded as far as its description allows (this may download)'
    if not _yes(question + ('; your copies are kept as .bak.' if changed else '.'), yes):
        raise SystemExit('nothing updated')
    from .engine_client import stop

    stop(name)  # a running process would keep the old code
    for f in changed:
        b = os.path.join(target, f)
        if os.path.exists(b):
            shutil.copy2(b, b + '.bak')
        shutil.copy2(os.path.join(src, f), b)
    _forget()
    spec = find(name)
    uv, py = _uv(), venv_python(name)
    if not py:
        _install(target, spec)
    else:
        for cmd in install_commands(uv, py, spec, upgrade=True):
            _run(cmd)
    print(f'updated {name}')
