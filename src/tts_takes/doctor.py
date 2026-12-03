"""`tts-takes doctor`: what is installed and what is missing, with the fix for each.
`tts-takes connect-claude`: write the project's .mcp.json so Claude Code can open the notebook."""

import json
import os
import socket
import subprocess
import sys

from .engines import ENGINES, engine_class

OK, NO, WARN = 'ok ', 'NO ', ' ! '


def _line(mark, what, fix=''):
    print(f'  [{mark}] {what}' + (f'\n        -> {fix}' if fix else ''))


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

    used = {t['engine'] for t in project.takes.values()} if project else set(ENGINES)
    for name in ENGINES:
        if name not in used:
            continue
        print(f'\n{name}')
        try:
            py = engine_python(project, name) if project else None
        except SystemExit as e:
            problems += 1
            _line(NO, str(e), f'install it: see README, "Install" ({name})')
            continue
        if py:
            r = subprocess.run(
                [py, '-c', f'import {"kokoro_onnx" if name == "kokoro" else "chatterbox"}'], capture_output=True, text=True
            )
            if r.returncode == 0:
                _line(OK, f'installed ({py if py != sys.executable else "this Python"})')
            else:
                problems += 1
                _line(NO, f'not importable in {py}', f'reinstall: uv pip install --python {py} -e ".[{name}]"')
                continue
        opts = project.engine_opts.get(name, {}) if project else {}
        if name == 'kokoro':
            e = engine_class('kokoro')(opts)
            from .engines.kokoro import FILES

            missing = [f for f in FILES if not os.path.exists(os.path.join(e.model_dir(), f))]
            if missing:
                _line(
                    WARN,
                    f'model files not downloaded yet ({", ".join(missing)})',
                    'they are offered for download (with a question) on the first `tts-takes generate`',
                )
            else:
                _line(OK, f'model files in {e.model_dir()} ({len(e.list_voices())} voices)')
        if name == 'chatterbox':
            local = opts.get('model_dir') or os.environ.get('TTS_TAKES_CHATTERBOX_DIR')
            if local:
                ok = all(
                    os.path.exists(os.path.join(os.path.expanduser(local), f))
                    for f in ('ve.safetensors', 't3_cfg.safetensors', 's3gen.safetensors', 'tokenizer.json')
                )
                _line(OK if ok else NO, f'weights in {local}' + ('' if ok else ': some files missing'))
                problems += not ok
            else:
                r = subprocess.run(
                    [
                        py,
                        '-c',
                        'from huggingface_hub import try_to_load_from_cache as t;'
                        'print(all(isinstance(t("ResembleAI/chatterbox", f), str) for f in '
                        '["ve.safetensors","t3_cfg.safetensors","s3gen.safetensors","tokenizer.json","conds.pt"]))',
                    ],
                    capture_output=True,
                    text=True,
                )
                if r.stdout.strip() == 'True':
                    _line(OK, 'weights in the Hugging Face cache')
                else:
                    _line(
                        WARN,
                        'weights not downloaded yet (about 3 GB)',
                        'they are offered for download (with a question) on the first `tts-takes generate`',
                    )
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


def connect_claude(config_path, name='tts-takes'):
    """Add (or update) this project in .mcp.json next to the config, the file Claude Code reads for project servers."""
    config_path = os.path.abspath(config_path)
    if not os.path.exists(config_path):
        raise SystemExit(f'no config at {config_path}')
    root = os.path.dirname(config_path)
    exe = os.path.join(os.path.dirname(sys.executable), 'tts-takes')
    if not os.path.exists(exe):
        exe = sys.executable
        args = ['-m', 'tts_takes', 'mcp', config_path]
    else:
        args = ['mcp', config_path]
    path = os.path.join(root, '.mcp.json')
    data = json.load(open(path)) if os.path.exists(path) else {}
    old = data.setdefault('mcpServers', {}).get(name)
    entry = {'command': exe, 'args': args}
    env = {k: v for k, v in os.environ.items() if k.startswith('TTS_TAKES_') or k in ('HF_HOME', 'HF_HUB_OFFLINE')}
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
