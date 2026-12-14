"""`tts-takes doctor`: what is installed and what is missing, with the fix for each.
`tts-takes connect-claude`: write the project's .mcp.json so Claude Code can open the notebook."""

import json
import os
import shutil
import socket
import subprocess
import sys

from .generate import list_voices
from .manage import venv_python
from .specs import catalog_folder, find, known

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
    local = spec.model_dir(opts) if not m.get('hf_repo') else (opts.get('model_dir') or os.environ.get(m.get('dir_env', '')))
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
    r = subprocess.run(
        [
            py,
            '-c',
            'import sys, json; from huggingface_hub import try_to_load_from_cache as t;'
            'print(all(isinstance(t(sys.argv[1], f, revision=sys.argv[3] or None), str) for f in json.loads(sys.argv[2])))',
            m['hf_repo'],
            json.dumps(files),
            m.get('revision') or '',
        ],
        capture_output=True,
        text=True,
    )
    if r.stdout.strip() == 'True':
        _line(OK, 'model files in the Hugging Face cache')
    else:
        _line(WARN, 'model files not downloaded yet' + (f' ({m["size"]})' if m.get('size') else ''), LATER)
    return 0


def doctor(config_path):
    from .generate import engine_python
    from .project import Project

    problems = 0
    print('tts-takes', sys.modules['tts_takes'].__version__, 'on Python', sys.version.split()[0])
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
            spec = find(name)
            py = engine_python(project, name)  # also without a config: the lookup does not need one
        except SystemExit as e:
            problems += 1
            _line(NO, str(e), f'tts-takes engine add {name}' if catalog_folder(name) else '')
            continue
        module = spec.runtime.get('module') or spec.adapter.partition(':')[0]
        r = subprocess.run([py, '-c', f'import {module}'], capture_output=True, text=True)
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
        opts = project.engine_opts.get(name, {}) if project else {}
        problems += _models(spec, opts, py, project)
        if name == 'chatterbox':
            r = subprocess.run([py, '-c', 'import perth; perth.PerthImplicitWatermarker()'], capture_output=True, text=True)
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
        if os.path.exists(mcp) and 'tts-takes' in json.load(open(mcp)).get('mcpServers', {}):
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
    """The variables of this environment the MCP server needs too (where engines and models are): TTS_TAKES_*,
    HF_HOME and HF_HUB_OFFLINE."""
    keep = ('HF_HOME', 'HF_HUB_OFFLINE')
    return {k: v for k, v in sorted(os.environ.items()) if k.startswith('TTS_TAKES_') or k in keep}


def connect_claude(config_path, name='tts-takes'):
    """Add (or update) this project in .mcp.json next to the config, the file Claude Code reads for project servers."""
    config_path = os.path.abspath(config_path)
    if not os.path.exists(config_path):
        raise SystemExit(f'no config at {config_path}')
    root = os.path.dirname(config_path)
    exe, prefix = mcp_command()
    args = [*prefix, 'mcp', config_path]
    path = os.path.join(root, '.mcp.json')
    data = json.load(open(path)) if os.path.exists(path) else {}
    old = data.setdefault('mcpServers', {}).get(name)
    entry = {'command': exe, 'args': args}
    env = mcp_env()
    if env:  # model locations set in this shell must reach the server Claude Code starts
        entry['env'] = env
    data['mcpServers'][name] = entry
    with open(path, 'w') as f:
        json.dump(data, f, indent=2)
        f.write('\n')
    print(('updated' if old else 'wrote'), path)
    print(
        f'Start Claude Code in {root} (it asks once whether to trust the "{name}" server), then say:\n'
        '  "Read my tts-takes notebook and work on the open messages."'
    )
