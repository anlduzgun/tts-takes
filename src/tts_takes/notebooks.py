"""Jupyter-style Audio Lab Notebooks (`notebooks/<slug>.lab.json`) inside any tts-takes project.

A notebook holds ordered cells:
- `markdown`: rich notes, direction briefs, or script drafts
- `synth`: text + target duration + multi-engine Run Matrix + generated audio outputs with acoustic telemetry
- `compare`: A/B Arena pinning outputs across cells with optional Blind Mode and voting
- Future Faz 2 cell kinds (`agent_review`, `audio_slice`) pass through cleanly without schema breakage.

Audio outputs are stored under `<project.out>/audio/_nb_<notebook_id>/<cell_id>/<output_id>.wav` (plus `.json`),
never colliding with script line folders and always remaining plain readable files on disk.
"""

import glob
import json
import os
import re
import secrets as pysecrets
import shutil
import time

from . import scriptfile
from .generate import synth_single
from .platform_io import read_text, replace_file, temp_path
from .specs import find
from .store import _duration, change_region, make_critique, set_critique_status

SLUG_RE = re.compile(r'[^a-z0-9_-]+')


def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%S')


def _uid(prefix):
    return f'{prefix}_{pysecrets.token_hex(4)}'


def _slug(title):
    s = SLUG_RE.sub('-', (title or 'notebook').strip().lower()).strip('-_')
    return s[:48] or 'notebook'


def _nb_path(project, notebook_id):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', notebook_id or ''):
        raise SystemExit(f'invalid notebook id "{notebook_id}"')
    return os.path.join(project.notebooks_dir, f'{notebook_id}.lab.json')


def _read_nb(path):
    return json.loads(read_text(path))


def _write_nb(project, notebook_id, data):
    os.makedirs(project.notebooks_dir, exist_ok=True)
    data['updated'] = _now()
    path = _nb_path(project, notebook_id)
    tmp = temp_path(path)
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write('\n')
    replace_file(tmp, path)
    return data


def list_notebooks(project):
    """Summaries of all notebooks in the project, newest updated first."""
    if not os.path.isdir(project.notebooks_dir):
        return []
    out = []
    for path in sorted(glob.glob(os.path.join(glob.escape(project.notebooks_dir), '*.lab.json'))):
        try:
            nb = _read_nb(path)
        except (OSError, ValueError):
            continue
        cells = nb.get('cells') or []
        outputs = sum(len(c.get('outputs') or []) for c in cells if c.get('kind') == 'synth')
        out.append(
            {
                'id': nb.get('id') or os.path.basename(path)[: -len('.lab.json')],
                'title': nb.get('title') or nb.get('id') or 'Untitled',
                'cell_count': len(cells),
                'output_count': outputs,
                'created': nb.get('created'),
                'updated': nb.get('updated'),
            }
        )
    return sorted(out, key=lambda x: x.get('updated') or '', reverse=True)


def get_notebook(project, notebook_id):
    path = _nb_path(project, notebook_id)
    if not os.path.exists(path):
        raise SystemExit(f'notebook "{notebook_id}" not found')
    return _read_nb(path)


def create_notebook(project, title='Voice Exploration', cells=None, notebook_id=None):
    base = notebook_id or _slug(title)
    now = _now()
    if cells is None:
        cells = [
            {
                'id': _uid('c'),
                'kind': 'synth',
                'title': 'First Voice Experiment',
                'text': 'Every star you see is a [[sun]], sending its light across billions of years.',
                'max': 5.0,
                'targets': _default_targets(project),
                'outputs': [],
            }
        ]
    with project.locked():
        # Allocate generated IDs under the write lock and keep deleted IDs free for restore.
        nid = base
        k = 2
        while os.path.exists(_nb_path(project, nid)) or (not notebook_id and os.path.exists(_trash_path(project, nid))):
            nid = f'{base}-{k}'
            k += 1
        nb = {
            'schema': 1,
            'id': nid,
            'title': title.strip() or 'Untitled Notebook',
            'created': now,
            'updated': now,
            'cells': cells,
        }
        _write_nb(project, nid, nb)
    project.store.log('you', 'notebook_create', notebook=nid, title=nb['title'])
    return nb


def _default_targets(project):
    """Build initial cell targets from the project's Voice Cast if configured (otherwise empty — model-agnostic)."""
    targets = []
    for name, t in list(project.takes.items())[:3]:
        targets.append(
            {
                'id': _uid('t'),
                'label': name,
                'engine': t['engine'],
                'settings': dict(t['settings']),
                'seed': t.get('seed', 7),
            }
        )
    return targets


def update_notebook(project, notebook_id, title=None):
    with project.locked():
        nb = get_notebook(project, notebook_id)
        if title is not None and title.strip():
            nb['title'] = title.strip()
        return _write_nb(project, notebook_id, nb)


def _trash_path(project, notebook_id):
    _nb_path(project, notebook_id)  # validates the id
    return os.path.join(project.notebooks_dir, '.trash', f'{notebook_id}.lab.json')


def delete_notebook(project, notebook_id):
    """Soft-delete: move the notebook to `notebooks/.trash/<id>.lab.json` (so it can be restored)."""
    path = _nb_path(project, notebook_id)
    trash = _trash_path(project, notebook_id)
    with project.locked():
        if not os.path.exists(path):
            raise SystemExit(f'notebook "{notebook_id}" not found')
        os.makedirs(os.path.dirname(trash), exist_ok=True)
        replace_file(path, trash)
    project.store.log('you', 'notebook_delete', notebook=notebook_id)


def restore_notebook(project, notebook_id):
    """Move a soft-deleted notebook back from `notebooks/.trash/` and return it."""
    path = _nb_path(project, notebook_id)
    trash = _trash_path(project, notebook_id)
    with project.locked():
        if not os.path.exists(trash):
            raise SystemExit(f'notebook "{notebook_id}" not found in trash')
        if os.path.exists(path):
            raise SystemExit(f'notebook "{notebook_id}" already exists')
        replace_file(trash, path)
        nb = _read_nb(path)
    project.store.log('you', 'notebook_restore', notebook=notebook_id)
    return nb


def _find_cell(nb, cell_id):
    for i, c in enumerate(nb.get('cells') or []):
        if c.get('id') == cell_id:
            return i, c
    raise SystemExit(f'cell "{cell_id}" not found in notebook "{nb.get("id")}"')


CELL_KINDS = ('markdown', 'synth', 'compare', 'agent_review', 'audio_slice')


def restore_cell(project, notebook_id, cell, index):
    """Re-insert a previously deleted cell (id, outputs and all) at `index` (clamped). Used by Undo."""
    if not isinstance(cell, dict) or not isinstance(cell.get('id'), str) or not cell['id']:
        raise SystemExit('cell must be an object with an "id"')
    if cell.get('kind') not in CELL_KINDS:
        raise SystemExit(f'unknown cell kind "{cell.get("kind")}"')
    with project.locked():
        nb = get_notebook(project, notebook_id)
        cells = nb.setdefault('cells', [])
        if any(c.get('id') == cell['id'] for c in cells):
            raise SystemExit(f'cell "{cell["id"]}" already exists in notebook "{notebook_id}"')
        try:
            idx = int(index)
        except (TypeError, ValueError):
            idx = len(cells)
        idx = max(0, min(idx, len(cells)))
        cells.insert(idx, cell)
        _write_nb(project, notebook_id, nb)
    return cell


def _who(by):
    """Who a run or fork goes into the log as: the person for the studio's own runs, else the agent that asked."""
    return 'you' if by in (None, '', 'notebook', 'you') else by


def add_cell(project, notebook_id, kind='synth', after_id=None, data=None, by='you'):
    """Add a cell; `by` is kept on the cell only when someone other than the person (an agent) added it."""
    if kind not in CELL_KINDS:
        raise SystemExit(f'unknown cell kind "{kind}"')
    data = dict(data or {})
    cell = {'id': _uid('c'), 'kind': kind}
    if kind == 'markdown':
        cell.update({'title': data.get('title') or 'Direction Notes', 'markdown': data.get('markdown') or ''})
    elif kind == 'synth':
        cell.update(
            {
                'title': data.get('title') or 'Synthesis Cell',
                'text': data.get('text') or '',
                'max': data.get('max'),
                'targets': data.get('targets') if data.get('targets') is not None else _default_targets(project),
                'outputs': [],
            }
        )
    elif kind == 'compare':
        cell.update(
            {
                'title': data.get('title') or 'A/B Blind Arena',
                'blind': bool(data.get('blind', True)),
                'items': list(data.get('items') or []),
                'votes': {},
            }
        )
    else:
        cell.update(data)
    if by and by != 'you':
        cell['by'] = by

    with project.locked():
        nb = get_notebook(project, notebook_id)
        cells = nb.setdefault('cells', [])
        if after_id:
            idx, _ = _find_cell(nb, after_id)
            cells.insert(idx + 1, cell)
        else:
            cells.append(cell)
        _write_nb(project, notebook_id, nb)
    if by and by != 'you':
        project.store.log(by, 'notebook_cell', notebook=notebook_id, cell=cell['id'], kind=kind)
    return cell


def update_cell(project, notebook_id, cell_id, patch):
    allowed = {'title', 'markdown', 'text', 'max', 'targets', 'blind', 'items', 'votes'}
    with project.locked():
        nb = get_notebook(project, notebook_id)
        _, cell = _find_cell(nb, cell_id)
        for k, v in (patch or {}).items():
            if k in allowed:
                cell[k] = v
        _write_nb(project, notebook_id, nb)
    return cell


def delete_cell(project, notebook_id, cell_id):
    with project.locked():
        nb = get_notebook(project, notebook_id)
        idx, _ = _find_cell(nb, cell_id)
        nb['cells'].pop(idx)
        _write_nb(project, notebook_id, nb)


def move_cell(project, notebook_id, cell_id, direction):
    step = 1 if int(direction) > 0 else -1
    with project.locked():
        nb = get_notebook(project, notebook_id)
        idx, cell = _find_cell(nb, cell_id)
        nxt = idx + step
        if not 0 <= nxt < len(nb['cells']):
            raise SystemExit('cell is already at the edge')
        nb['cells'][idx], nb['cells'][nxt] = nb['cells'][nxt], cell
        _write_nb(project, notebook_id, nb)
    return nb


def _save_output_json(project, rel_wav, rec):
    json_path = project.file(rel_wav[:-4] + '.json')
    os.makedirs(os.path.dirname(json_path), exist_ok=True)
    tmp = temp_path(json_path)
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(rec, f, indent=1, ensure_ascii=False)
        f.write('\n')
    replace_file(tmp, json_path)


def run_cell(project, notebook_id, cell_id, target_ids=None, log=print, by='notebook'):
    """Run all (or selected) targets in a synth cell and append their measured audio outputs. `by`: 'notebook' for
    the studio's own runs, or the agent that asked for them."""
    nb = get_notebook(project, notebook_id)
    _, cell = _find_cell(nb, cell_id)
    if cell.get('kind') != 'synth':
        raise SystemExit('only synthesis cells can be executed')
    text = (cell.get('text') or '').strip()
    if not text:
        raise SystemExit('cell text is empty')
    targets = list(cell.get('targets') or [])
    if target_ids:
        wanted = set(target_ids)
        targets = [t for t in targets if t.get('id') in wanted]
    if not targets:
        raise SystemExit('add at least one model target to this cell before running')

    created = []
    nb_folder = f'_nb_{notebook_id}'
    for t in targets:
        oid = _uid('out')
        rel_wav = f'audio/{nb_folder}/{cell_id}/{oid}.wav'
        abs_wav = project.file(rel_wav)
        eng = t['engine']
        spec = find(eng, project=project)
        seed = t.get('seed')
        if seed is None and not spec.deterministic:
            seed = int(pysecrets.randbelow(2**31 - 1) + 1)
        tid = t.get('id')
        log(f'target:{tid}:start')
        try:
            rec = synth_single(
                project,
                engine=eng,
                text=text,
                settings=t.get('settings') or {},
                seed=seed,
                out_path=abs_wav,
                emphasis=t.get('emphasis') or {},
                phonemes=t.get('phonemes'),
                label=f'{notebook_id}/{cell_id} {t.get("label") or eng}',
                by=by,
                log=log,
            )
        except BaseException:
            log(f'target:{tid}:failed')
            raise
        out_rec = {
            'id': oid,
            'target_id': t.get('id'),
            'label': t.get('label') or f'{eng}',
            'file': rel_wav,
            'parent': None,
            'starred': False,
            'hidden': False,
            'note': '',
            'critiques': [],
            'transcript_diff': None,
            **rec,
        }
        out_rec['by'] = by
        _save_output_json(project, rel_wav, out_rec)
        # A later engine may fail. Keep completed takes and merge edits made during generation.
        with project.locked():
            nb = get_notebook(project, notebook_id)
            _, live = _find_cell(nb, cell_id)
            live.setdefault('outputs', []).append(out_rec)
            _write_nb(project, notebook_id, nb)
        created.append(out_rec)
        log(f'target:{tid}:done')

    project.store.log(_who(by), 'notebook_run', notebook=notebook_id, cell=cell_id, count=len(created))
    return created


def fork_output(
    project,
    notebook_id,
    cell_id,
    output_id,
    engine=None,
    settings=None,
    text=None,
    seed=None,
    emphasis=None,
    phonemes=None,
    label=None,
    note='',
    log=print,
    by='notebook',
    origin='',
):
    """Create a tweaked child output from an existing notebook output, keeping parent lineage. `by`: 'notebook' for
    the studio's own forks, or the agent that made it; `origin`: why, in one line (kept only when given)."""
    nb = get_notebook(project, notebook_id)
    _, cell = _find_cell(nb, cell_id)
    base = next((o for o in cell.get('outputs') or [] if o.get('id') == output_id), None)
    if not base:
        raise SystemExit(f'output "{output_id}" not found')
    eng = engine or base['engine']
    spec = find(eng, project=project)
    merged = dict(base.get('settings') or {}) if eng == base['engine'] else dict(spec.defaults)
    merged.update(settings or {})
    src_text = text if text is not None else (base.get('source_text') or cell.get('text') or '')
    if not src_text.strip():
        raise SystemExit('text cannot be empty')
    oid = _uid('out')
    nb_folder = f'_nb_{notebook_id}'
    rel_wav = f'audio/{nb_folder}/{cell_id}/{oid}.wav'
    abs_wav = project.file(rel_wav)
    rec = synth_single(
        project,
        engine=eng,
        text=src_text,
        settings=merged,
        seed=seed,
        out_path=abs_wav,
        emphasis=emphasis if emphasis is not None else base.get('emphasis'),
        phonemes=phonemes if phonemes is not None else base.get('phonemes'),
        label=f'{notebook_id}/{cell_id} {label or base.get("label") or eng} (fork)',
        by=by,
        log=log,
    )
    out_rec = {
        'id': oid,
        'target_id': base.get('target_id'),
        'label': label or f'{base.get("label") or eng} (fork)',
        'file': rel_wav,
        'parent': output_id,
        'starred': False,
        'hidden': False,
        'note': note or '',
        'critiques': [],
        'transcript_diff': None,
        **rec,
    }
    out_rec['by'] = by
    origin = ' '.join(str(origin or '').split())
    if origin:
        out_rec['origin'] = origin
    _save_output_json(project, rel_wav, out_rec)
    with project.locked():
        nb = get_notebook(project, notebook_id)
        _, cell = _find_cell(nb, cell_id)
        cell.setdefault('outputs', []).append(out_rec)
        _write_nb(project, notebook_id, nb)
    project.store.log(
        _who(by), 'notebook_fork', notebook=notebook_id, cell=cell_id, output=oid, parent=output_id, why=origin or None
    )
    return out_rec


def _find_output(cell, output_id):
    out = next((o for o in cell.get('outputs') or [] if o.get('id') == output_id), None)
    if not out:
        raise SystemExit(f'output "{output_id}" not found')
    return out


def update_output(project, notebook_id, cell_id, output_id, starred=None, hidden=None, note=None, region=None, who='you'):
    with project.locked():
        nb = get_notebook(project, notebook_id)
        _, cell = _find_cell(nb, cell_id)
        out = _find_output(cell, output_id)
        if starred is not None:
            out['starred'] = bool(starred)
        if hidden is not None:
            out['hidden'] = bool(hidden)
        if note is not None:
            out['note'] = ' '.join(str(note).split())
        if region is not None:
            change_region(out, region)
        _write_nb(project, notebook_id, nb)
        if region is not None:
            project.store.log(who, 'region_note', notebook=notebook_id, cell=cell_id, output=output_id, count=len(out['regions']))
    return out


def add_critique(project, notebook_id, cell_id, output_id, fields, who):
    """Add a structured critique (an agent's proposal, see store.make_critique) to a notebook output. Like region
    notes, it is kept in the notebook. Returns the critique."""
    with project.locked():
        nb = get_notebook(project, notebook_id)
        _, cell = _find_cell(nb, cell_id)
        out = _find_output(cell, output_id)
        c = make_critique(fields, who, _duration(out, project.file(out['file']) if out.get('file') else ''))
        out['critiques'] = [x for x in out.get('critiques') or [] if isinstance(x, dict)] + [c]
        _write_nb(project, notebook_id, nb)
        project.store.log(
            c['by'], 'critique', notebook=notebook_id, cell=cell_id, output=output_id, id=c['id'], summary=c['summary']
        )
    return c


def update_critique_status(project, notebook_id, cell_id, output_id, critique_id, status, who='you'):
    """Mark a notebook output's critique open, applied or dismissed. Returns {critique, critiques}."""
    with project.locked():
        nb = get_notebook(project, notebook_id)
        _, cell = _find_cell(nb, cell_id)
        out = _find_output(cell, output_id)
        res = set_critique_status(out, critique_id, status, who)
        _write_nb(project, notebook_id, nb)
        project.store.log(
            who, 'critique_status', notebook=notebook_id, cell=cell_id, output=output_id, id=critique_id, status=status
        )
    return res


def promote_to_script(project, notebook_id, cell_id, output_id=None, line_id=None):
    """Promote a synthesis cell's text (and optionally a chosen audio output) into the project's script.txt."""
    nb = get_notebook(project, notebook_id)
    _, cell = _find_cell(nb, cell_id)
    text = (cell.get('text') or '').strip()
    if not text:
        raise SystemExit('cannot promote an empty cell to script')
    lid = scriptfile.change(project, 'add', text=text, id=line_id or None, max=cell.get('max'))
    copied_take = None
    if output_id:
        out = next((o for o in cell.get('outputs') or [] if o.get('id') == output_id), None)
        if out and out.get('file') and os.path.exists(project.file(out['file'])):
            from .project import Project

            p2 = Project(project.config_path)
            raw_name = _slug(out.get('label') or out.get('engine') or 'lab')
            take_name = raw_name
            dst_wav = p2.file('audio', lid, take_name + '.wav')
            os.makedirs(os.path.dirname(dst_wav), exist_ok=True)
            shutil.copy2(project.file(out['file']), dst_wav)
            rec = {
                'take': take_name,
                'engine': out.get('engine'),
                'provider_type': out.get('provider_type', 'local'),
                'settings': out.get('settings') or {},
                'seed': out.get('seed', 0),
                'text': out.get('text') or text,
                'source_text': out.get('source_text') or text,
                'line_text': text,
                'phonemes': out.get('phonemes'),
                'emphasis': out.get('emphasis') or {},
                'by': 'notebook',
                'regions': out.get('regions', []),
                'critiques': [c for c in out.get('critiques') or [] if isinstance(c, dict)],
                'origin': f'promoted from {notebook_id}/{cell_id}',
                'parent': None,
                'created': out.get('created') or _now(),
                **{k: out[k] for k in ('dur', 'lufs', 'peak_db', 'pauses', 'pitch_hz', 'pitch_range_st', 'outline') if k in out},
            }
            p2.store.add_takes([(lid, take_name, rec)], who='notebook')
            p2.store.pick(lid, take_name, who='you')
            copied_take = take_name
        if out:
            with project.locked():
                nb = get_notebook(project, notebook_id)
                _, cell = _find_cell(nb, cell_id)
                live = next((o for o in cell.get('outputs') or [] if o.get('id') == output_id), None)
                if live is not None:
                    live['promoted_line'] = lid
                    _write_nb(project, notebook_id, nb)
    return {'line': lid, 'take': copied_take}
