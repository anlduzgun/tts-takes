"""`tts-takes doctor`: what is installed and what is missing, with the fix for each.
`tts-takes connect-claude`: write the project's .mcp.json so Claude Code can open the notebook."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile

from . import offline
from .engine_client import local_env, run_dir, run_in_engine
from .generate import list_voices
from .manage import venv_python
from .specs import catalog_folder, find, known, read

OK, NO, WARN = 'ok ', 'NO ', ' ! '


def _line(mark, what, fix=''):
    print(f'  [{mark}] {what}' + (f'\n        -> {fix}' if fix else ''))


LATER = 'they are offered for download (with a question) on the first `tts-takes generate`'


def _models(spec, opts, py, project):
    """Report whether the engine's model files are there (as its description lists them). Returns 1 on a problem."""
    m = spec.models
    files = [f if isinstance(f, str) else f['file'] for f in m.get('files', [])]
    if not files:
        return 0
    local = spec.model_dir(opts) if not m.get('hf_repo') else spec.explicit_model_dir(opts)
    if not local and m.get('hf_repo'):
        central = spec.hf_local_dir()
        if all(os.path.isfile(os.path.join(central, name)) for name in files):
            return _check_snapshot(central, m)
    if local:
        local = os.path.expanduser(local)
        missing = [f for f in files if not os.path.exists(os.path.join(local, f))]
        if not missing:
            voices = len(list_voices(project, spec.name)) if spec.voices == 'list' else 0
            _line(OK, f'model files in {local}' + (f' ({voices} voices)' if voices else ''))
            return 0
        if m.get('hf_repo'):  # a folder given by hand must be complete; nothing is downloaded into it
            _line(NO, f'model files in {local}: missing {", ".join(missing)}')
            return 1
        _line(WARN, f'model files not downloaded yet ({", ".join(missing)})', LATER)
        return 0
    r = run_in_engine(
        py,
        [
            '-c',
            'import sys, json, os; from huggingface_hub import try_to_load_from_cache as t;'
            'paths = [t(sys.argv[1], f, revision=sys.argv[3] or None) for f in json.loads(sys.argv[2])];'
            'print(os.path.dirname(paths[0]) if all(isinstance(p,str) for p in paths) else "")',
            m['hf_repo'],
            json.dumps(files),
            m.get('revision') or '',
        ],
        spec,
    )
    if r.returncode == 0 and r.stdout.strip():
        return _check_snapshot(r.stdout.strip(), m)
    _line(WARN, 'model files not downloaded yet' + (f' ({m["size"]})' if m.get('size') else ''), LATER)
    return 0


def _packages(spec, py, name):
    """Whether an added engine's environment holds exactly what its lock names (no network: uv compares offline)."""
    from . import manage

    if not spec.runtime.get('lock'):
        catalog = catalog_folder(name)
        if catalog and read(catalog).runtime.get('lock'):
            _line(WARN, 'added before its packages were locked: their versions are not pinned', f'tts-takes engine update {name}')
        return
    try:
        cmd = [manage._uv(), 'pip', 'sync', '--dry-run', '--offline', '--python', py, '--require-hashes',
               '--only-binary', ':all:', manage.lock_file(spec)]  # fmt: skip
    except SystemExit as e:
        _line(WARN, f'cannot compare its packages with its lock: {e}')
        return
    r = subprocess.run(cmd, capture_output=True, text=True, env=local_env(), cwd=run_dir())
    out = r.stdout + r.stderr
    if r.returncode:
        _line(WARN, 'cannot compare its packages with its lock offline', f'tts-takes engine update {name}')
        return
    drift = [ln.strip() for ln in out.splitlines() if ln.startswith((' - ', ' + ')) and 'tts-takes-engine' not in ln]
    if drift:
        _line(WARN, 'its packages differ from its lock: ' + ', '.join(drift[:6]) + (' ...' if len(drift) > 6 else ''),
              f'tts-takes engine update {name}')  # fmt: skip
    else:
        _line(OK, 'packages exactly as its lock names them')


def _check_snapshot(folder, models):
    from tts_takes_engine.integrity import verify_snapshot

    try:
        verify_snapshot(folder, models)
    except (OSError, SystemExit) as exc:
        _line(NO, str(exc))
        return 1
    _line(OK, f'model files in {folder}' + (' (SHA-256 verified)' if models.get('sha256') else ''))
    return 0


def _engine_box():
    """Check that engines run without internet here (offline.py). Returns 1 if the box is broken (engines would not
    start), 0 otherwise; a system without one, or with it turned off, is a warning."""
    if os.environ.get(offline.ALLOW_ENV) == '1':
        _line(WARN, f'engines run with internet ({offline.ALLOW_ENV}=1 is set)', f'unset {offline.ALLOW_ENV} to box them')
        return 0
    kind, why = offline.box()
    if not kind:
        _line(WARN, f'engines run with internet: {why}')
        return 0
    ok, how = offline.self_test()
    if ok:
        _line(OK, f'engines run without internet ({how})')
        return 0
    _line(NO, f'engines cannot be started without internet here: {how}', f'tell us; meanwhile {offline.ALLOW_ENV}=1')
    return 1


def doctor(config_path):
    from .generate import engine_python
    from .project import Project

    problems = 0
    print('tts-takes', sys.modules['tts_takes'].__version__, 'on Python', sys.version.split()[0])
    problems += _engine_box()
    project = None
    if os.path.exists(config_path):
        try:
            project = Project(config_path)
            _line(OK, f'config {os.path.relpath(config_path)}: {len(project.lines)} lines, {len(project.takes)} takes per line')
        except SystemExit as e:
            problems += 1
            _line(NO, f'config {config_path}: {e}', 'fix the config or the script')
    else:
        _line(WARN, f'no config at {config_path}', 'make one with `tts-takes init`')

    used = {t['engine'] for t in project.takes.values()} if project else set(known())
    for name in [n for n in known() if n in used] + sorted(used - set(known())):
        print(f'\n{name}')
        try:
            spec = find(name, project=project)
            py = engine_python(project, name)  # also without a config: the lookup does not need one
        except SystemExit as e:
            problems += 1
            moved = project is not None and name in project.refused_opts  # the message says where it goes instead
            _line(NO, str(e), f'tts-takes engine add {name}' if catalog_folder(name) and not moved else '')
            continue
        module = spec.runtime.get('module') or spec.adapter.partition(':')[0]
        r = run_in_engine(py, ['-c', 'import importlib, sys; importlib.import_module(sys.argv[1])', module], spec)
        if r.returncode == 0:
            added = py == venv_python(name)
            _line(OK, 'added (' + os.path.dirname(os.path.dirname(os.path.dirname(py))) + ')' if added else f'installed in {py}')
            if not added and catalog_folder(name):
                _line(WARN, 'not added under ~/.tts-takes yet (still works)', f'optional: tts-takes engine add {name}')
        else:
            problems += 1
            fix = f'tts-takes engine update {name}' if py == venv_python(name) else f'tts-takes engine add {name}'
            _line(NO, f'not importable in {py}', fix)
            continue
        if spec.provider_type != 'cloud' and spec.runtime.get('kind') != 'builtin':
            boxed, how = offline.status(spec)
            if boxed:
                _line(OK, f'runs without internet ({how})')
            else:
                _line(WARN, f'runs with internet: {how}')
        if py == venv_python(name):
            _packages(spec, py, name)
        opts = project.engine_opts.get(name, {}) if project else {}
        problems += _models(spec, opts, py, project)
        if name == 'chatterbox':
            r = run_in_engine(py, ['-c', 'import perth; perth.PerthImplicitWatermarker()'], spec)
            if r.returncode == 0:
                _line(OK, 'watermarker loads')
            else:
                problems += 1
                _line(
                    NO,
                    'the Perth watermarker does not load, so Chatterbox cannot run',
                    f'uv pip install --python {py} "setuptools<81"',
                )

    if project:
        print('\nproject')
        for t in project.takes.values():
            ref = t['settings'].get('ref')
            if ref and not ref.startswith('kokoro:') and not os.path.exists(project.path(ref)):
                problems += 1
                _line(NO, f'take {t["name"]}: reference clip {ref} not found')
        mcp = os.path.join(project.root, '.mcp.json')
        try:
            connected = 'tts-takes' in _read_mcp_config(mcp).get('mcpServers', {})
        except (SystemExit, OSError) as exc:
            _line(WARN, str(exc))
        else:
            if connected:
                _line(OK, 'notebook connected to Claude Code (.mcp.json)')
            else:
                _line(WARN, 'notebook not connected to Claude Code', 'optional: tts-takes connect-claude')
    with socket.socket() as s:
        free = s.connect_ex(('127.0.0.1', 8765)) != 0
    _line(OK if free else WARN, 'port 8765 is free' if free else 'port 8765 is in use (a page already running, or use --port)')
    print('\n' + ('everything needed is there' if not problems else f'{problems} problem(s) above'))
    return problems


def mcp_command():
    """How to start `tts-takes` from an MCP client: (command, args before `mcp`). The tts-takes next to this Python
    first, then the one on PATH, else this Python with `-m tts_takes`."""
    exe = os.path.join(os.path.dirname(sys.executable), 'tts-takes.exe' if os.name == 'nt' else 'tts-takes')
    if os.path.exists(exe):
        return exe, []
    found = shutil.which('tts-takes')
    if found:
        return found, []
    return sys.executable, ['-m', 'tts_takes']


def mcp_env():
    """Only persist connection settings. Never copy session download approval or provider keys into a project."""
    keep = {
        'HF_HOME',
        'HF_HUB_CACHE',
        'HF_HUB_OFFLINE',
        'TTS_TAKES_HOME',
        'TTS_TAKES_RUN',
        'TTS_TAKES_ENGINE_IDLE',
        'TTS_TAKES_SECRET_BACKEND',
        'TTS_TAKES_AGENT',
    }
    return {
        k: v
        for k, v in sorted(os.environ.items())
        if k in keep or (k.startswith('TTS_TAKES_') and k.endswith(('_DIR', '_PYTHON')))
    }


def _read_mcp_config(path):
    data = {}
    if os.path.exists(path):
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
        except ValueError:
            raise SystemExit(f'{path} contains invalid JSON. Left unchanged.') from None
        if not isinstance(data, dict) or not isinstance(data.get('mcpServers', {}), dict):
            raise SystemExit(f'{path} has an invalid MCP configuration. Left unchanged.')
    return data


def connect_claude(config_path, name='tts-takes'):
    """Add (or update) this project in .mcp.json next to the config, the file Claude Code reads for project servers."""
    config_path = os.path.abspath(config_path)
    if not os.path.exists(config_path):
        raise SystemExit(f'no config at {config_path}')
    root = os.path.dirname(config_path)
    exe, prefix = mcp_command()
    args = [*prefix, 'mcp', config_path]
    path = os.path.join(root, '.mcp.json')
    if os.path.islink(path):
        raise SystemExit(f'{path} is a symbolic link. Update the MCP configuration manually.')
    data = _read_mcp_config(path)
    old = data.setdefault('mcpServers', {}).get(name)
    entry = {'command': exe, 'args': args}
    env = mcp_env()
    if env:  # model locations set in this shell must reach the server Claude Code starts
        entry['env'] = env
    data['mcpServers'][name] = entry
    fd, tmp = tempfile.mkstemp(dir=root, prefix='.mcp-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
            f.write('\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    print(('updated' if old else 'wrote'), path)
    print(
        f'Start Claude Code in {root} (it asks once whether to trust the "{name}" server), then say:\n'
        '  "Read my tts-takes notebook and work on the open messages."'
    )
