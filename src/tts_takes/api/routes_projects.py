"""Project workspace, zero-TOML settings, Voice Cast, Script Studio, takes, notes, and export routes."""

import glob
import os
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, FiniteFloat, ValidationError

from .. import config_edit, notebooks, projects, scriptfile, secrets, specs
from ..export import export as run_export
from ..generate import ensure_measured, generate, make_variant, phonemize
from ..project import Project
from . import engine_ops
from .routes_notebooks import start_cell_run

router = APIRouter()

SCRATCH_TITLE = 'Quick Lab'


def _proj(pid: str) -> Project:
    cfg = projects.find(pid)
    if not cfg or not os.path.exists(cfg):
        raise HTTPException(status_code=404, detail='project not found')
    return Project(cfg)


def _check_cloud_consent(project, engine_names):
    try:
        problem = secrets.missing_cloud_consent(engine_names, project)
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if problem:
        raise HTTPException(status_code=400, detail=problem)


def _project_refs(p: Project):
    items = []
    seen = set()
    for pat in ('refs/*', '*.wav'):
        for full in sorted(glob.glob(os.path.join(glob.escape(p.root), pat))):
            if not os.path.isfile(full):
                continue
            ext = os.path.splitext(full)[1].lower()
            if ext not in ('.wav', '.mp3', '.m4a', '.flac', '.ogg'):
                continue
            rel = os.path.relpath(full, p.root).replace(os.sep, '/')
            if rel in seen:
                continue
            seen.add(rel)
            items.append(
                {
                    'name': os.path.basename(full),
                    'rel': rel,
                    'size': os.path.getsize(full),
                    'source': 'project',
                    'url': f'/api/projects/{projects.pid(p.config_path)}/audio/{rel}',
                }
            )
    for full in sorted(glob.glob(os.path.join(glob.escape(p.file('refs')), '*@*.wav'))):
        name = os.path.basename(full)
        key = 'kokoro:' + name[:-4]
        items.append(
            {
                'name': key,
                'rel': key,
                'size': os.path.getsize(full),
                'source': 'kokoro',
                'url': f'/api/projects/{projects.pid(p.config_path)}/audio/out-refs/{name}',
            }
        )
    return items


def _export_files(p: Project):
    d = p.export_dir
    if not os.path.isdir(d):
        return []
    out = []
    for f in sorted(os.listdir(d)):
        full = os.path.join(d, f)
        if os.path.isfile(full) and (f.endswith('.wav') or f == 'manifest.json'):
            out.append({'name': f, 'size': os.path.getsize(full), 'path': full})
    return out


class CreateProjectBody(BaseModel):
    folder: str
    title: str
    template: str = 'lab'
    takes: list[dict] = []
    script_text: str | None = None
    export_dir: str | None = None
    vault_note: str | None = None
    target_lufs: float = -18.0


class OpenProjectBody(BaseModel):
    path: str


class CastProfileBody(BaseModel):
    entry: dict
    old_name: str | None = None


class ScriptOpBody(BaseModel):
    op: str
    line: str | None = None
    text: str | None = None
    max: float | str | None = None
    after: str | None = None
    id: str | None = None
    by: int | None = None


class ScriptImportBody(BaseModel):
    text: str
    replace: bool = False


class PickBody(BaseModel):
    line: str
    variant: str | None = None


class NoteBody(BaseModel):
    line: str
    variant: str
    note: str = ''


class NotebookTake(BaseModel):
    notebook: str
    cell: str
    output: str


class ScriptTake(BaseModel):
    line: str
    variant: str
    created: str | None = None


class RegionNoteBody(BaseModel):
    target: NotebookTake | ScriptTake
    id: str | None = None
    start_s: FiniteFloat | None = None
    end_s: FiniteFloat | None = None
    text: str | None = None
    delete: bool = False


class CritiqueStatusBody(BaseModel):
    target: NotebookTake | ScriptTake
    id: str
    status: Literal['open', 'applied', 'dismissed']


class HideBody(BaseModel):
    line: str
    variant: str
    hidden: bool = True


class GenerateBody(BaseModel):
    lines: list[str] | None = None
    takes: list[str] | None = None
    force: bool = False


class VariantBody(BaseModel):
    line: str
    base: str
    engine: str | None = None
    settings: dict | None = None
    text: str | None = None
    phonemes: str | None = None
    emphasis: dict | None = None
    seed: int | None = None
    note: str = ''


class ExportBody(BaseModel):
    dest: str | None = None
    apply_gain: bool = False
    save_dest: bool = False


class MessageBody(BaseModel):
    text: str
    line: str | None = None
    variant: str | None = None


class MessageDoneBody(BaseModel):
    id: int
    done: bool = True


class ScratchRunBody(BaseModel):
    text: str
    engines: list[str] | None = None


def _scratch_project() -> Project:
    """Create (once) or reuse the "Quick Lab" project at ~/.tts-takes/scratch, registered in the projects list."""
    folder = os.path.join(specs.home(), 'scratch')
    fresh = not os.path.exists(os.path.join(folder, 'tts-takes.toml'))
    cfg = config_edit.create_project_wizard(folder=folder, title=SCRATCH_TITLE, template='lab')
    p = Project(cfg)
    if fresh:
        # The lab template seeds a sample notebook; turn it into an empty "Quick Lab" notebook.
        for s in notebooks.list_notebooks(p):
            nb = notebooks.update_notebook(p, s['id'], title=SCRATCH_TITLE)
            for c in list(nb.get('cells') or []):
                notebooks.delete_cell(p, s['id'], c['id'])
    return p


def _engine_ready(e: dict) -> bool:
    return bool(e.get('runnable')) and e.get('availability') in ('ready', 'installed') and e.get('models_ready', True)


@router.post('/api/scratch/run')
def scratch_run(body: ScratchRunBody, request: Request):
    text = (body.text or '').strip()
    if not text:
        raise HTTPException(status_code=400, detail='enter some text to try')
    try:
        p = _scratch_project()
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    hub = {e['name']: e for e in engine_ops.list_hub_engines(p)}
    if body.engines:
        chosen = []
        for name in body.engines:
            e = hub.get(name)
            if not e or not _engine_ready(e):
                raise HTTPException(status_code=400, detail=f'engine "{name}" is not ready; set it up in Model Hub first')
            chosen.append(e)
        _check_cloud_consent(p, [e['name'] for e in chosen])
    else:
        consented = secrets.load_preferences().get('cloud_consent') or {}
        chosen = [e for e in hub.values() if _engine_ready(e) and (e.get('provider_type') != 'cloud' or consented.get(e['name']))]
    if not chosen:
        raise HTTPException(
            status_code=400,
            detail='No ready engines: install a local engine (and its model) or add a cloud API key with consent in Model Hub.',
        )

    existing = notebooks.list_notebooks(p)
    nid = existing[0]['id'] if existing else notebooks.create_notebook(p, title=SCRATCH_TITLE, cells=[])['id']
    targets = [
        {
            'id': notebooks._uid('t'),
            'label': e.get('title') or e['name'],
            'engine': e['name'],
            'settings': dict(e.get('defaults') or {}),
            'seed': 7,
        }
        for e in chosen
    ]
    title = text if len(text) <= 48 else text[:47].rstrip() + '…'
    try:
        cell = notebooks.add_cell(p, nid, kind='synth', data={'title': title, 'text': text, 'targets': targets})
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    pid = projects.pid(p.config_path)
    job = start_cell_run(request.app.state.jobs, Project(p.config_path), pid, nid, cell['id'])
    return {'project_id': pid, 'notebook_id': nid, 'cell_id': cell['id'], 'job': job}


@router.get('/api/projects')
def list_projects(request: Request):
    items = []
    for s in projects.summaries():
        if not s.get('error'):
            try:
                p = Project(s['config'])
                s['notebook_count'] = len(notebooks.list_notebooks(p))
                s['cast_count'] = len(p.takes)
                s['export_dir'] = projects.short(p.export_dir)
                active = request.app.state.jobs.active_for(s['id'])
                if active and not s.get('busy'):
                    s['busy'] = {'by': 'studio', 'what': [j['label'] for j in active]}
            except Exception:
                pass
        items.append(s)
    return {'tts_takes': True, 'projects': items, 'list': projects.list_file()}


@router.post('/api/projects/create')
def create_project(body: CreateProjectBody):
    try:
        cfg = config_edit.create_project_wizard(
            folder=body.folder,
            title=body.title,
            template=body.template,
            takes=body.takes,
            script_text=body.script_text,
            export_dir=body.export_dir,
            vault_note=body.vault_note,
            target_lufs=body.target_lufs,
        )
        return {'id': projects.pid(cfg), 'config': cfg}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/open')
def open_project(body: OpenProjectBody):
    try:
        cfg = projects.add(body.path)
        return {'id': projects.pid(cfg), 'config': cfg}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.delete('/api/projects/{pid}')
def remove_project(pid: str):
    try:
        projects.remove(pid)
        return {'ok': True}
    except SystemExit as e:
        raise HTTPException(status_code=404, detail=str(e)) from None


@router.get('/api/projects/{pid}')
def get_project_state(pid: str, request: Request):
    p = _proj(pid)
    ensure_measured(p)
    st = p.store
    return {
        'id': pid,
        'title': p.cfg.get('title') or os.path.basename(p.root),
        'root': p.root,
        'short_root': projects.short(p.root),
        'audio_root': p.out,
        'config_path': p.config_path,
        'script': os.path.relpath(p.script_path, p.root),
        'export_dir': p.export_dir,
        'short_export_dir': projects.short(p.export_dir),
        'vault_note': p.cfg.get('vault_note') or '',
        'target_lufs': p.target_lufs,
        'editable': scriptfile.editable(p),
        'pronounce': p.pronounce,
        'version': p.version(),
        'lines': p.lines,
        'takes': p.takes,
        'raw_takes': p.cfg.get('takes') or [],
        'files': st.takes(),
        'picks': st.picks(),
        'notes': st.notes(),
        'hidden': st.hidden(),
        'messages': st.messages(),
        'refs': _project_refs(p),
        'notebooks': notebooks.list_notebooks(p),
        'exports': _export_files(p),
        'jobs': request.app.state.jobs.list(project_id=pid, limit=25),
        'engines': engine_ops.list_hub_engines(p),
    }


@router.patch('/api/projects/{pid}/settings')
def patch_project_settings(pid: str, body: dict):
    try:
        p = config_edit.update_project_settings(_proj(pid), body)
        return {'ok': True, 'title': p.cfg.get('title'), 'export_dir': p.export_dir, 'target_lufs': p.target_lufs}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/cast')
def upsert_cast(pid: str, body: CastProfileBody):
    try:
        p = config_edit.upsert_cast_profile(_proj(pid), body.entry, old_name=body.old_name)
        return {'ok': True, 'takes': p.takes, 'raw_takes': p.cfg.get('takes') or []}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.delete('/api/projects/{pid}/cast/{name}')
def remove_cast(pid: str, name: str):
    try:
        p = config_edit.delete_cast_profile(_proj(pid), name)
        return {'ok': True, 'takes': p.takes, 'raw_takes': p.cfg.get('takes') or []}
    except SystemExit as e:
        raise HTTPException(status_code=404, detail=str(e)) from None


@router.post('/api/projects/{pid}/script')
def edit_script(pid: str, body: ScriptOpBody):
    p = _proj(pid)
    kw = {k: v for k, v in body.model_dump().items() if k != 'op' and v is not None}
    if body.op == 'edit' and 'max' not in kw:
        kw['max'] = None if body.max is None else body.max
    try:
        lid = scriptfile.change(p, body.op, **kw)
        return {'ok': True, 'line': lid}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/script/import')
def import_script_lines(pid: str, body: ScriptImportBody):
    p = _proj(pid)
    if not scriptfile.editable(p):
        raise HTTPException(status_code=400, detail='this script is read-only (edit_script = false)')
    raw_lines = [ln.strip() for ln in (body.text or '').splitlines() if ln.strip() and not ln.strip().startswith('#')]
    if not raw_lines:
        raise HTTPException(status_code=400, detail='paste at least one non-empty line')
    if body.replace:
        with p.locked():
            tmp = p.script_path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write('\n'.join(raw_lines) + '\n')
            os.replace(tmp, p.script_path)
        p2 = Project(p.config_path)
        p2.store.refresh()
        return {'ok': True, 'added': len(p2.lines)}
    added = []
    for ln in raw_lines:
        added.append(scriptfile.change(Project(p.config_path), 'add', text=ln))
    return {'ok': True, 'added': len(added), 'lines': added}


@router.post('/api/projects/{pid}/pick')
def set_pick(pid: str, body: PickBody):
    try:
        _proj(pid).store.pick(body.line, body.variant or None)
        return {'ok': True}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/note')
def set_note(pid: str, body: NoteBody):
    try:
        _proj(pid).store.note(body.line, body.variant, body.note)
        return {'ok': True}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/region-note')
def region_note(pid: str, body: RegionNoteBody):
    p = _proj(pid)
    target = body.target
    change = body.model_dump(exclude={'target'})
    try:
        if isinstance(target, NotebookTake):
            out = notebooks.update_output(p, target.notebook, target.cell, target.output, region=change)
            regions = out['regions']
        else:
            regions = p.store.region_note(target.line, target.variant, target.created, change)
        return {'regions': regions}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/critiques/status')
def set_critique_status(pid: str, payload: dict):
    """Mark an agent's critique of a take or a notebook output open, applied or dismissed (the person decides)."""
    p = _proj(pid)
    try:
        body = CritiqueStatusBody.model_validate(payload)
    except ValidationError as e:  # 400, not 422: an unknown status or target is a bad request like any other here
        problems = '; '.join(f'{".".join(str(x) for x in err["loc"]) or "body"}: {err["msg"]}' for err in e.errors())
        raise HTTPException(status_code=400, detail=problems[:400]) from None
    target = body.target
    try:
        if isinstance(target, NotebookTake):
            return notebooks.update_critique_status(
                p, target.notebook, target.cell, target.output, body.id, body.status, who='you'
            )
        return p.store.update_critique_status(target.line, target.variant, body.id, body.status, 'you', target.created)
    except SystemExit as e:
        msg = str(e)
        raise HTTPException(status_code=404 if 'not found' in msg else 400, detail=msg) from None


@router.post('/api/projects/{pid}/hide')
def set_hidden(pid: str, body: HideBody):
    try:
        _proj(pid).store.hide(body.line, body.variant, body.hidden)
        return {'ok': True}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/generate')
def start_generate(pid: str, body: GenerateBody, request: Request):
    p = _proj(pid)
    if not p.takes:
        raise HTTPException(status_code=400, detail='add at least one Voice Cast profile before generating script lines')
    if not p.lines:
        raise HTTPException(status_code=400, detail='add at least one line to your script first')
    chosen_takes = [p.takes[t] for t in (body.takes or p.takes) if t in p.takes]
    _check_cloud_consent(p, {t['engine'] for t in chosen_takes})
    label = f'Generate line {", ".join(body.lines)}' if body.lines else f'Generate all missing takes ({len(p.lines)} lines)'
    jobs = request.app.state.jobs
    return jobs.start(
        'generate',
        label,
        lambda log: generate(Project(p.config_path), body.lines, body.takes, body.force, log=log),
        project_id=pid,
        meta={'lines': body.lines},
    )


@router.post('/api/projects/{pid}/variant')
def start_variant(pid: str, body: VariantBody, request: Request):
    p = _proj(pid)
    eng = body.engine
    if not eng:
        rec = p.store.take(body.line, body.base)
        eng = (rec or {}).get('engine') or (p.takes.get(body.base.split('~')[0]) or {}).get('engine')
    if eng:
        _check_cloud_consent(p, [eng])
    jobs = request.app.state.jobs
    return jobs.start(
        'variant',
        f'Tweak {body.line} / {body.base}',
        lambda log: make_variant(
            Project(p.config_path),
            body.line,
            body.base,
            settings=body.settings,
            text=body.text,
            phonemes=body.phonemes,
            emphasis=body.emphasis,
            seed=body.seed,
            engine=body.engine,
            note=body.note,
            by='studio',
            log=log,
        ),
        project_id=pid,
        meta={'line': body.line, 'base': body.base},
    )


@router.post('/api/projects/{pid}/phonemize')
def get_phonemes(pid: str, body: dict):
    try:
        ph = phonemize(_proj(pid), body['engine'], body.get('settings') or {}, body['text'])
        return {'phonemes': ph}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/export')
def export_project(pid: str, body: ExportBody):
    p = _proj(pid)
    dest = os.path.abspath(os.path.expanduser(body.dest.strip())) if (body.dest and body.dest.strip()) else None
    if body.save_dest and dest:
        p = config_edit.update_project_settings(p, {'export_dir': dest})
    try:
        r = run_export(p, dest=dest, apply_gain=body.apply_gain, log=lambda m: None)
        r['short_dest'] = projects.short(r['dest'])
        return r
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/message')
def add_message(pid: str, body: MessageBody):
    try:
        mid = _proj(pid).store.message('you', body.text, body.line, body.variant)
        return {'id': mid}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/message/done')
def mark_message_done(pid: str, body: MessageDoneBody):
    _proj(pid).store.set_done([body.id], body.done)
    return {'ok': True}
