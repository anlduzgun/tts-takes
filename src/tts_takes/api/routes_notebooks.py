"""Audio Lab Notebook CRUD, cell execution, output forking, and Promote-to-Script endpoints."""

import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import notebooks, projects, secrets, specs
from ..project import Project

router = APIRouter()


def _proj(pid: str) -> Project:
    cfg = projects.find(pid)
    if not cfg or not os.path.exists(cfg):
        raise HTTPException(status_code=404, detail='project not found')
    return Project(cfg)


def _check_cloud_consent(engine_names):
    prefs = secrets.load_preferences()
    consented = prefs.get('cloud_consent') or {}
    for eng in engine_names:
        s = specs.find(eng)
        if s.provider_type == 'cloud' and not consented.get(eng):
            raise HTTPException(
                status_code=400,
                detail=f'{s.title} sends text to a cloud API. Confirm cloud consent in Model Hub first.',
            )


class CreateNotebookBody(BaseModel):
    title: str = 'Voice Exploration'


class RenameNotebookBody(BaseModel):
    title: str


class AddCellBody(BaseModel):
    kind: str = 'synth'
    after_id: str | None = None
    data: dict | None = None


class MoveCellBody(BaseModel):
    direction: int


class RunCellBody(BaseModel):
    target_ids: list[str] | None = None


class ForkOutputBody(BaseModel):
    engine: str | None = None
    settings: dict | None = None
    text: str | None = None
    seed: int | None = None
    emphasis: dict | None = None
    phonemes: str | None = None
    label: str | None = None
    note: str = ''


class OutputPatchBody(BaseModel):
    starred: bool | None = None
    hidden: bool | None = None
    note: str | None = None


class PromoteBody(BaseModel):
    output_id: str | None = None
    line_id: str | None = None


class RestoreCellBody(BaseModel):
    cell: dict
    index: int = 0


def _status_for(e: SystemExit) -> int:
    """Map notebook SystemExit messages to HTTP status: missing → 404, duplicate → 409, else 400."""
    msg = str(e)
    if 'not found' in msg:
        return 404
    if 'already exists' in msg:
        return 409
    return 400


@router.get('/api/projects/{pid}/notebooks')
def list_project_notebooks(pid: str):
    return {'notebooks': notebooks.list_notebooks(_proj(pid))}


@router.post('/api/projects/{pid}/notebooks')
def create_project_notebook(pid: str, body: CreateNotebookBody):
    try:
        return {'notebook': notebooks.create_notebook(_proj(pid), title=body.title)}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.get('/api/projects/{pid}/notebooks/{nid}')
def get_project_notebook(pid: str, nid: str):
    try:
        return {'notebook': notebooks.get_notebook(_proj(pid), nid)}
    except SystemExit as e:
        raise HTTPException(status_code=404, detail=str(e)) from None


@router.patch('/api/projects/{pid}/notebooks/{nid}')
def rename_project_notebook(pid: str, nid: str, body: RenameNotebookBody):
    try:
        return {'notebook': notebooks.update_notebook(_proj(pid), nid, title=body.title)}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.delete('/api/projects/{pid}/notebooks/{nid}')
def remove_project_notebook(pid: str, nid: str):
    try:
        notebooks.delete_notebook(_proj(pid), nid)
        return {'ok': True}
    except SystemExit as e:
        raise HTTPException(status_code=404, detail=str(e)) from None


@router.post('/api/projects/{pid}/notebooks/{nid}/restore')
def restore_project_notebook(pid: str, nid: str):
    try:
        return {'notebook': notebooks.restore_notebook(_proj(pid), nid)}
    except SystemExit as e:
        raise HTTPException(status_code=_status_for(e), detail=str(e)) from None


@router.post('/api/projects/{pid}/notebooks/{nid}/cells/restore')
def restore_deleted_cell(pid: str, nid: str, body: RestoreCellBody):
    try:
        return {'cell': notebooks.restore_cell(_proj(pid), nid, body.cell, body.index)}
    except SystemExit as e:
        raise HTTPException(status_code=_status_for(e), detail=str(e)) from None


@router.post('/api/projects/{pid}/notebooks/{nid}/cells')
def create_cell(pid: str, nid: str, body: AddCellBody):
    try:
        return {'cell': notebooks.add_cell(_proj(pid), nid, kind=body.kind, after_id=body.after_id, data=body.data)}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.patch('/api/projects/{pid}/notebooks/{nid}/cells/{cid}')
def patch_cell(pid: str, nid: str, cid: str, body: dict):
    try:
        return {'cell': notebooks.update_cell(_proj(pid), nid, cid, body)}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.delete('/api/projects/{pid}/notebooks/{nid}/cells/{cid}')
def remove_cell(pid: str, nid: str, cid: str):
    try:
        notebooks.delete_cell(_proj(pid), nid, cid)
        return {'ok': True}
    except SystemExit as e:
        raise HTTPException(status_code=404, detail=str(e)) from None


@router.post('/api/projects/{pid}/notebooks/{nid}/cells/{cid}/move')
def reorder_cell(pid: str, nid: str, cid: str, body: MoveCellBody):
    try:
        return {'notebook': notebooks.move_cell(_proj(pid), nid, cid, body.direction)}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


def start_cell_run(jobs, p: Project, pid: str, nid: str, cid: str, target_ids=None):
    """Validate a synth cell (targets, text, cloud consent) and run it as a background job. Returns the job."""
    try:
        nb = notebooks.get_notebook(p, nid)
        _, cell = notebooks._find_cell(nb, cid)
        targets = list(cell.get('targets') or [])
        if target_ids:
            targets = [t for t in targets if t.get('id') in set(target_ids)]
        if not targets:
            raise SystemExit('add at least one model target before running this cell')
        if not (cell.get('text') or '').strip():
            raise SystemExit('cell text is empty')
        _check_cloud_consent([t['engine'] for t in targets])
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None

    return jobs.start(
        'synth_cell',
        f'Run cell "{cell.get("title") or cid}" ({len(targets)} target{"s" if len(targets) != 1 else ""})',
        lambda log: notebooks.run_cell(Project(p.config_path), nid, cid, target_ids=target_ids, log=log),
        project_id=pid,
        meta={'notebook_id': nid, 'cell_id': cid},
    )


@router.post('/api/projects/{pid}/notebooks/{nid}/cells/{cid}/run')
def execute_cell(pid: str, nid: str, cid: str, body: RunCellBody, request: Request):
    return start_cell_run(request.app.state.jobs, _proj(pid), pid, nid, cid, target_ids=body.target_ids)


@router.post('/api/projects/{pid}/notebooks/{nid}/cells/{cid}/outputs/{oid}/fork')
def fork_cell_output(pid: str, nid: str, cid: str, oid: str, body: ForkOutputBody, request: Request):
    p = _proj(pid)
    try:
        nb = notebooks.get_notebook(p, nid)
        _, cell = notebooks._find_cell(nb, cid)
        base = next((o for o in cell.get('outputs') or [] if o.get('id') == oid), None)
        if not base:
            raise SystemExit(f'output "{oid}" not found')
        eng = body.engine or base['engine']
        _check_cloud_consent([eng])
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None

    jobs = request.app.state.jobs
    return jobs.start(
        'fork_output',
        f'Fork {base.get("label") or oid}',
        lambda log: notebooks.fork_output(
            Project(p.config_path),
            nid,
            cid,
            oid,
            engine=body.engine,
            settings=body.settings,
            text=body.text,
            seed=body.seed,
            emphasis=body.emphasis,
            phonemes=body.phonemes,
            label=body.label,
            note=body.note,
            log=log,
        ),
        project_id=pid,
        meta={'notebook_id': nid, 'cell_id': cid, 'parent_output_id': oid},
    )


@router.patch('/api/projects/{pid}/notebooks/{nid}/cells/{cid}/outputs/{oid}')
def patch_output(pid: str, nid: str, cid: str, oid: str, body: OutputPatchBody):
    try:
        out = notebooks.update_output(_proj(pid), nid, cid, oid, starred=body.starred, hidden=body.hidden, note=body.note)
        return {'output': out}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post('/api/projects/{pid}/notebooks/{nid}/cells/{cid}/promote')
def promote_cell(pid: str, nid: str, cid: str, body: PromoteBody):
    try:
        res = notebooks.promote_to_script(_proj(pid), nid, cid, output_id=body.output_id, line_id=body.line_id)
        return {'ok': True, **res}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
