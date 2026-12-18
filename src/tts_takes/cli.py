"""tts-takes: several takes of every narration line, a page to pick the best by ear, an export with a manifest.

  tts-takes init [DIR]                    copy the example project (config + script) into DIR
  tts-takes generate [CONFIG]             make every take that does not exist yet
  tts-takes listen [CONFIG]               open the listening page (http://localhost:8765); outside a project, all projects
  tts-takes projects [add|remove PATH]    the projects on the home page
  tts-takes migrate [CONFIG] [--all]      turn an older project's files into today's (opening it does the same)
  tts-takes again CONFIG LINE TAKE        one more take of a line with a new seed (also a button on the page)
  tts-takes export [CONFIG] [--to DIR]    copy the picked takes and write manifest.json
  tts-takes status [CONFIG]               lines, takes and picks so far
  tts-takes voices                        the built-in Kokoro voices
  tts-takes engines                       the engines: added or not, running or not
  tts-takes engine add NAME|FOLDER        install an engine under ~/.tts-takes in its own environment (uses uv)
  tts-takes engine remove|update NAME     remove or refresh one; `engine stop [NAME]` frees running engines' memory
  tts-takes watermark FILE...             check files for Chatterbox's Perth watermark
  tts-takes doctor [CONFIG]               what is installed and what is missing
  tts-takes connect-claude [CONFIG]       let Claude Code read the notebook (writes .mcp.json)
  tts-takes mcp [CONFIG]                  the MCP server agents start (Claude Code, Codex, Gemini CLI, ...): every
                                          project on the list; CONFIG makes one the default (see the README)

CONFIG defaults to tts-takes.toml in the current folder (for `mcp`: none, every project; tools take `project`).
"""

import argparse
import os
import re
import sys
import time


def _project(path):
    from .project import Project
    from .projects import remember

    if not os.path.exists(path):
        raise SystemExit(f'no config at {path} (make one with `tts-takes init`)')
    p = Project(path)
    remember(p.config_path)  # shown on the home page from now on
    return p


def cmd_init(a):
    from .projects import create

    _, missing = create(a.dir, a.title)
    if missing:
        print(
            f'The example takes for {", ".join(missing)} are commented out: not installed. '
            + ' / '.join(f'`tts-takes engine add {n}`' for n in missing)
            + ' adds them (then remove the # in front of their [[takes]]).'
        )
    print('Next: edit script.txt and the [[takes]] in tts-takes.toml, then run `tts-takes generate`.')


def _only_installed_takes(text):
    """Comment out the example's [[takes]] whose engine is not installed. Returns (text, [missing engine names])."""
    from .generate import engine_python

    have, missing, out = {}, [], []
    for chunk in re.split(r'(?m)^(?=\[\[takes\]\])', text):
        m = re.search(r'(?m)^engine\s*=\s*"([^"]+)"', chunk)
        if chunk.startswith('[[takes]]') and m:
            name = m.group(1)
            if name not in have:
                try:
                    engine_python(None, name)
                    have[name] = True
                except SystemExit:
                    have[name] = False
                    missing.append(name)
            if not have[name]:
                chunk = ''.join(ln if not ln.strip() or ln.startswith('#') else '# ' + ln for ln in chunk.splitlines(True))
        out.append(chunk)
    return ''.join(out), missing


def cmd_generate(a):
    from .generate import generate

    if a.yes:
        os.environ['TTS_TAKES_YES'] = '1'
    p = _project(a.config)
    n = generate(p, a.lines, a.takes, a.force)
    if n:
        print(f'done. Listen with: tts-takes listen {os.path.relpath(a.config)}')


def _studio_running(port):
    """Recognize Studio (by the one address it answers without its link) before opening a browser or starting a
    second instance."""
    import json
    import urllib.request
    from http.client import HTTPException

    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz', timeout=1.5) as response:
            data = json.load(response)
            return isinstance(data, dict) and data.get('tts_takes') is True
    except (OSError, ValueError, HTTPException):
        return False


def _studio_link(port, path):
    """The link that opens the studio on `port` signed in, read from its private token file; None if this account
    cannot read it (a studio another account or Docker started)."""
    from .api.access import link, read_token

    token = read_token(port)
    return link(f'http://localhost:{port}', token, path) if token else None


def _open_when_ready(port, path, timeout=60):
    """Cold imports can take several seconds on a new install. Wait for this studio to answer."""
    import webbrowser

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _studio_running(port) and _studio_link(port, path):
            webbrowser.open(_studio_link(port, path))
            return
        time.sleep(0.2)
    print('Studio startup is taking longer than expected. Once ready, open the link printed above.', file=sys.stderr)


def cmd_listen(a):
    from .projects import pid

    if a.legacy:
        print('--legacy now opens Audio Lab Studio. You can remove the flag.', file=sys.stderr)
    config = a.config or ('tts-takes.toml' if os.path.exists('tts-takes.toml') else None)
    path = '/'
    if config:
        config = _project(config).config_path
        path = f'/projects/{pid(config)}'
    if _studio_running(a.port):
        url = _studio_link(a.port, path)
        if not url:
            raise SystemExit(
                f'A studio is already running on port {a.port}, but not one this account started: open it with the link '
                'printed where it started (Docker: `docker compose logs studio`), or use --port for one of your own.'
            )
        print(f'tts-takes is already running on port {a.port}: {url}')
        if not a.no_browser:
            import webbrowser

            webbrowser.open(url)
        return
    if not a.no_browser:
        import threading

        threading.Thread(target=_open_when_ready, args=(a.port, path), daemon=True).start()
    from .api.app import serve_studio

    serve_studio(config, a.port)


def cmd_projects(a):
    from . import projects

    if a.action in ('add', 'remove') and not a.path:
        raise SystemExit(f'tts-takes projects {a.action} needs a project folder or its tts-takes.toml')
    if a.action == 'add':
        print('on the list:', projects.add(a.path))
    elif a.action == 'remove':
        projects.remove(a.path)
        print('taken off the list (no file was touched):', a.path)
    for s in projects.summaries():
        state = s.get('error') or f'{s["picked"]}/{s["lines"]} picked' + (f', {s["changed"]} changed' if s['changed'] else '')
        print(f'{s["title"] or "?":<34} {state:<28} {s["folder"]}')
    print(f'({projects.list_file()})')


def cmd_migrate(a):
    from . import projects
    from .project import Project

    if a.all:
        configs = projects.load()
    else:
        configs = [_project(a.config).config_path]
    for c in configs:
        try:
            p = Project(c)
        except (SystemExit, Exception) as e:
            print(f'skipped {projects.short(c)}: {str(e)[:200]}')
            continue
        old = p.store.outdated_files()
        if a.check:
            print(f'would convert {projects.short(p.root)}: {", ".join(old)}' if old else f'up to date: {projects.short(p.root)}')
            continue
        if old:
            p.store.convert()
            kept = projects.short(p.file('.tts-takes', 'old'))
            print(f'converted {projects.short(p.root)}: {", ".join(old)} (old files kept in {kept})')
        notes = p.store.refresh()  # tts-takes' parts of the line notes as today's tts-takes writes them
        if notes:
            print(f'updated {len(notes)} line note{"s" if len(notes) != 1 else ""} in {projects.short(p.lines_dir)}')
        elif not old:
            print(f'up to date: {projects.short(p.root)}')
        note = p.write_vault_note() if p.cfg.get('vault_note') else None
        if note:
            print(f'vault note: {projects.short(note)}')


def cmd_again(a):
    from .generate import reroll

    v = reroll(_project(a.config), a.line, a.take)
    print('new take:', v)


def cmd_export(a):
    from .export import export

    p = _project(a.config)
    export(p, os.path.abspath(a.to) if a.to else None, a.apply_gain)  # --to is read from where you are, like any path you type


def cmd_status(a):
    from .project import outdated

    p = _project(a.config)
    files, picks = p.store.takes(), p.store.picks()
    print(f'{len(p.lines)} lines, {len(p.takes)} takes per line: {", ".join(p.takes)}')
    changed = []
    for l in p.lines:
        have = files.get(l['id'], {})
        old = any(outdated(l, have[t]) for t in p.takes if t in have)
        changed += [l['id']] if old else []
        print(
            f'{l["id"]:>6}  {len(have):2d} takes  {"pick " + picks[l["id"]] if l["id"] in picks else "no pick":<24} '
            f'{l["text"][:60]}{"  (text changed)" if old else ""}'
        )
    if changed:
        print(f'The text of {", ".join(changed)} changed: `tts-takes generate` makes new takes and keeps the old ones.')


def cmd_voices(a):
    from .generate import list_voices

    names = list_voices(None, 'kokoro')
    if not names:
        raise SystemExit('no Kokoro voices found: is Kokoro installed and its model downloaded? (tts-takes doctor)')
    print(' '.join(names))
    print(
        'First letter: language (a American English, b British English, e Spanish, f French, h Hindi, i Italian, j Japanese, '
        'p Brazilian Portuguese, z Mandarin). Second: f female, m male.'
    )


def cmd_engines(a):
    from .engine_client import idle_seconds, running
    from .generate import engine_python
    from .manage import venv_python
    from .specs import find, known

    procs = running()
    for name in known():
        s = find(name)
        caps = [c for c, on in (('seed', not s.deterministic), ('timings', s.timed), ('phonemes', s.phonemes)) if on]
        mine = [p for p in procs if p['engine'] == name]
        state = ', '.join(f'running (pid {p["pid"]}, for {(time.time() - p["started"]) / 60:.0f} min)' for p in mine)
        print(f'{name:<12} {s.title}')
        print(f'{"":<12} {", ".join(s.languages) or "-"}; {", ".join(caps) or "no seed"}; {s.source}')
        try:
            py = engine_python(None, name)
            where = 'added' if py == venv_python(name) else f'in {py}'
        except SystemExit:
            where = f'not installed: tts-takes engine add {name}'
        print(f'{"":<12} {where}' + (f'; {state}' if state else ''))
    idle = idle_seconds()
    print(
        f'\nAn engine process keeps its model loaded and stops after {idle / 60:g} min without use '
        '(TTS_TAKES_ENGINE_IDLE, in seconds). `tts-takes engine stop` stops them now.'
    )


def cmd_engine(a):
    from . import manage

    if a.action == 'stop':
        from .engine_client import stop

        n = stop(a.name)
        print(f'stopped {n} engine process(es)' if n else 'no engine process was running')
        return
    if not a.name:
        raise SystemExit(f'tts-takes engine {a.action} needs a name' + (' or a folder' if a.action == 'add' else ''))
    getattr(manage, a.action)(a.name, yes=a.yes)


def cmd_watermark(a):
    try:
        import perth
    except ImportError:
        raise SystemExit('needs the Chatterbox environment (resemble-perth)')
    from .audio import read_mono

    wm = perth.PerthImplicitWatermarker()
    for f in a.files:
        x, sr = read_mono(f)
        print(f'{wm.get_watermark(x, sample_rate=sr):.2f}  {f}')
    print('1.00 = watermark found (AI-generated), 0.00 = none found.')


def cmd_doctor(a):
    from .doctor import doctor

    sys.exit(1 if doctor(a.config) else 0)


def cmd_connect(a):
    from .doctor import connect_claude

    connect_claude(a.config)


def cmd_mcp(a):
    from .mcp import serve

    serve(os.path.abspath(a.config) if a.config else None)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='tts-takes', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    cfg = dict(nargs='?', default='tts-takes.toml', help='the project config (default: tts-takes.toml)')

    s = sub.add_parser('init', help='copy the example project into a folder')
    s.add_argument('dir', nargs='?', default='.')
    s.add_argument('--title', help='the project title (shown on the pages)')
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser('generate', help='make every take that does not exist yet')
    s.add_argument('config', **cfg)
    s.add_argument('--lines', nargs='+', metavar='ID', help='only these line ids')
    s.add_argument('--takes', nargs='+', metavar='NAME', help='only these takes')
    s.add_argument('--force', action='store_true', help='make them again even if they exist')
    s.add_argument('--yes', action='store_true', help='download missing model files without asking')
    s.set_defaults(fn=cmd_generate)

    s = sub.add_parser('listen', help='open the Audio Lab studio (http://localhost:8765)')
    s.add_argument('config', nargs='?', help='the project config (default: tts-takes.toml here, else the home view)')
    s.add_argument('--port', type=int, default=8765)
    s.add_argument('--no-browser', action='store_true')
    s.add_argument('--legacy', action='store_true', help=argparse.SUPPRESS)
    s.set_defaults(fn=cmd_listen)

    s = sub.add_parser('projects', help='the projects on the home page; add or remove one (files are never touched)')
    s.add_argument('action', nargs='?', choices=['list', 'add', 'remove'], default='list')
    s.add_argument('path', nargs='?', help='a project folder or its tts-takes.toml (remove: or its id)')
    s.set_defaults(fn=cmd_projects)

    s = sub.add_parser('migrate', help="turn an older project's files into today's (opening it does the same)")
    s.add_argument('config', **cfg)
    s.add_argument('--all', action='store_true', help='every project on the home page')
    s.add_argument('--check', action='store_true', help='only say what would change')
    s.set_defaults(fn=cmd_migrate)

    s = sub.add_parser('again', help='one more take of a line, same settings, new seed')
    s.add_argument('config')
    s.add_argument('line')
    s.add_argument('take')
    s.set_defaults(fn=cmd_again)

    s = sub.add_parser('export', help='copy the picked takes and write manifest.json')
    s.add_argument('config', **cfg)
    s.add_argument('--to', help='destination folder, from the current folder (default: <out>/export)')
    s.add_argument(
        '--apply-gain',
        action='store_true',
        help='write the files already levelled to the target loudness (gain 1 in the manifest)',
    )
    s.set_defaults(fn=cmd_export)

    s = sub.add_parser('status', help='lines, takes and picks so far')
    s.add_argument('config', **cfg)
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser('voices', help='list the built-in Kokoro voices')
    s.set_defaults(fn=cmd_voices)

    s = sub.add_parser('engines', help='the engines: added or not, running or not')
    s.set_defaults(fn=cmd_engines)

    s = sub.add_parser('engine', help='add, remove, update or stop an engine')
    s.add_argument('action', choices=['add', 'remove', 'update', 'stop'])
    s.add_argument('name', nargs='?', help='an engine name (add: or a folder with an engine.toml); stop: all if omitted')
    s.add_argument('--yes', action='store_true', help='do not ask')
    s.set_defaults(fn=cmd_engine)

    s = sub.add_parser('watermark', help="check files for Chatterbox's Perth watermark")
    s.add_argument('files', nargs='+')
    s.set_defaults(fn=cmd_watermark)

    s = sub.add_parser('doctor', help='what is installed and what is missing')
    s.add_argument('config', **cfg)
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser('connect-claude', help='let Claude Code read the notebook (writes .mcp.json next to the config)')
    s.add_argument('config', **cfg)
    s.set_defaults(fn=cmd_connect)

    s = sub.add_parser('mcp', help='MCP server (stdio) so an agent (Claude Code, Codex, ...) can work on your projects with you')
    s.add_argument(
        'config',
        nargs='?',
        default=None,
        help='a project config to use by default (omitted: every project on the list; tools take `project`)',
    )
    s.set_defaults(fn=cmd_mcp)

    a = ap.parse_args(argv)
    if a.cmd != 'mcp' and hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(line_buffering=True)  # progress shows up in order even when piped to a file
    from .engine_client import EngineError

    try:
        a.fn(a)
    except EngineError as e:
        raise SystemExit(str(e))


if __name__ == '__main__':
    main()
