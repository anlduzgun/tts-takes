"""A note about the project in your notes vault: where its files are, what is picked, your notes, what waits for whom.

Set `vault_note` in the config to a Markdown file, say in the Obsidian vault you keep your notes in, and tts-takes
keeps that note up to date with every change (a take made, a pick, a note, a message, a script edit, an export):

    vault_note = "~/Documents/Notes/Projects/Starlight/Voice-over.md"

No audio goes there, only what there is to know about it, with the paths to the files. Like the line notes, the file
is yours as well: tts-takes writes only between its marks and its own front matter keys (`tts-takes`, `picked`);
the rest of the front matter is written once, when the note is made, and then left to you.
"""

import os
import re
import sys
import time

from .linenotes import LineNote, _yaml

HISTORY = 15

#: what a vault note may be: a Markdown file, never another file a config (or a page) names, such as ~/.zshrc
SUFFIXES = ('.md', '.markdown')


def check(value):
    """`value` for the `vault_note` setting, stripped; SystemExit if it names anything but a Markdown file."""
    v = (value or '').strip()
    if v and not v.lower().endswith(SUFFIXES):
        raise SystemExit(f'vault_note must be a Markdown file (.md): {v}')
    return v


def path(project):
    v = project.cfg.get('vault_note')
    return project.path(v) if v else None


def write(project):
    """Write the project's vault note if it has one and something in it changed; returns its path or None."""
    dest = path(project)
    if not dest:
        return None
    if not dest.lower().endswith(SUFFIXES):  # a config edited by hand: tell, and leave that file alone
        print(f'tts-takes: vault_note is not a Markdown file (.md), so it is not written: {dest}', file=sys.stderr)
        return None
    try:
        with open(dest, encoding='utf-8') as f:
            old = f.read()
    except FileNotFoundError:
        old = None
    n = LineNote(old) if old is not None else _new(project)
    _render(project, n)
    text = n.text()
    if text != old:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
        os.replace(tmp, dest)
    return dest


def _title(project):
    return project.cfg.get('title') or os.path.basename(project.root)


def _new(project):
    n = LineNote()
    n.front = [
        f'created: {time.strftime("%Y-%m-%d")}',
        'type: voiceover',
        f'project: {_yaml(_title(project))}',
        'status: active',
        'visibility: public',
        'tags: [tts-takes]',
        'picked:',
        'tts-takes:',
    ]
    n.body = ''
    return n


def _cell(s):
    s = re.sub(r'\[\[(.+?)\]\]', r'**\1**', ' '.join(str(s or '').split()))
    return s.replace('|', '\\|')


def _render(project, n):
    from .project import outdated
    from .projects import short
    from .store import _event

    p, st = project, project.store
    takes, picks, notes = st.takes(), st.picks(), st.notes()
    picked = sum(1 for l in p.lines if picks.get(l['id']) in takes.get(l['id'], {}))
    no_takes = sum(1 for l in p.lines if not takes.get(l['id']))
    changed = sum(1 for l in p.lines if any(outdated(l, r) for r in takes.get(l['id'], {}).values()))
    n.set('tts-takes', short(p.config_path))
    n.set('picked', f'{picked}/{len(p.lines)}')

    where = [
        ('Project', short(p.root)),
        ('Script', short(p.script_path)),
        ('Takes: audio, .json, log.jsonl', short(p.out)),
        ('Line notes', short(p.lines_dir)),
    ]
    if os.path.isdir(p.file('export')):
        where.append(('Export (with manifest.json)', short(p.file('export'))))
    out = [
        f'# {_cell(_title(p))}',
        '',
        "*Written by tts-takes from the project's files, again with every change. Write your own notes outside these marks.*",
        '',
        '| | |',
        '|---|---|',
        *[f'| {k} | `{v}` |' for k, v in where],
        f'| Studio | `tts-takes listen {short(p.config_path)}` |',
        '',
        ' · '.join(
            x
            for x in (
                f'**{picked} of {len(p.lines)} lines picked**',
                f'{no_takes} without takes' if no_takes else '',
                f'{changed} with text changed since their takes' if changed else '',
                f'{sum(len(v) for v in takes.values())} takes',
                ', '.join(sorted({t['engine'] for t in p.takes.values()})),
            )
            if x
        ),
        '',
        '## Lines',
        '| line | text | pick | file | notes |',
        '|---|---|---|---|---|',
    ]
    for l in p.lines:
        mine = takes.get(l['id'], {})
        pick = picks.get(l['id'])
        if pick in mine:
            rec = mine[pick]
            pick_cell = f'{pick} (old text)' if outdated(l, rec) else pick
            file_cell = f'`{os.path.relpath(p.file(rec["file"]), p.out)}`'
        else:
            pick_cell, file_cell = ('' if mine else 'no takes yet'), ''
        line_notes = '; '.join(f'{k.split("/", 1)[1]}: {v}' for k, v in notes.items() if k.split('/', 1)[0] == l['id'])
        out.append(f'| {_cell(l["id"])} | {_cell(l["text"])} | {_cell(pick_cell)} | {file_cell} | {_cell(line_notes)} |')
    waiting = st.messages(open_only=True)
    if waiting:
        out += ['', '## Waiting for Claude']
        out += [f'- {m["time"][:16]} · {_cell(m["text"])}' + (f' (line {m["line"]})' if m.get('line') else '') for m in waiting]
    events = [e for e in st.history() if e.get('what') != 'convert'][-HISTORY:]
    if events:
        out += ['', '## Recent changes']
        out += [
            f'- {e["time"][:16].replace("T", " ")} · ' + (f'{e["line"]} · ' if e.get('line') else '') + _cell(_event(e))
            for e in reversed(events)
        ]
    n.set_block('summary', '\n'.join(out), top=True)
