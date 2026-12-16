"""Model Hub, Cloud Credentials, Global Presets, Preferences, Jobs, and Doctor endpoints."""

import contextlib
import os
import sys

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import engine_client, manage, presets, projects, secrets, specs
from ..project import Project
from . import engine_ops
from .events import JobNotCancellable

router = APIRouter()


def _hub_changed(request, data):
    """Something the Model Hub shows changed: drop its cached payload, then tell the pages to ask again."""
    engine_ops.invalidate_hub_cache()
    request.app.state.bus.publish('hub_changed', data)


class ConfirmBody(BaseModel):
    confirm: bool = False


class SecretBody(BaseModel):
    api_key: str
    consent: bool = False


class ConsentBody(BaseModel):
    consent: bool = True


class TestProviderBody(BaseModel):
    api_key: str | None = None


class AuditionBody(BaseModel):
    engine: str
    text: str
    settings: dict = {}
    seed: int | None = None


class PresetBody(BaseModel):
    id: str | None = None
    name: str
    engine: str
    settings: dict = {}
    seed: int = 7
    description: str = ''
    tags: list[str] = []


@router.get('/api/hub/engines')
def hub_engines(project_id: str | None = None):
    proj = None
    if project_id:
        cfg = projects.find(project_id)
        if cfg and os.path.exists(cfg):
            proj = Project(cfg)
    return {'engines': engine_ops.list_hub_engines(proj), 'home': specs.home(), 'models_root': specs.models_root()}


def _local_engine(name):
    """The description of an engine that runs locally in an environment of its own: 404 if unknown, 400 if it is a
    cloud or built-in engine."""
    try:
        spec = specs.find(name)
    except SystemExit as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    if spec.provider_type == 'cloud' or spec.runtime.get('kind', 'python') != 'python':
        raise HTTPException(status_code=400, detail=f'{spec.title} needs no download and no environment of its own')
    return spec


ENGINE_JOB_KINDS = ('engine_setup', 'engine_install', 'engine_download', 'engine_update')


def _busy(request, name):
    """A job that is installing, downloading or updating this engine right now, if any."""
    for j in request.app.state.jobs.list(limit=200):
        if j['kind'] in ENGINE_JOB_KINDS and j['status'] in ('queued', 'running') and j['meta'].get('engine') == name:
            return j
    return None


def _not_busy(request, spec):
    """409 while a job is installing or downloading this engine: deleting under it would leave a broken half."""
    busy = _busy(request, spec.name)
    if busy:
        raise HTTPException(status_code=409, detail=f'{spec.title} is being set up ({busy["label"]}); cancel that first')


@router.post('/api/hub/engines/{name}/setup')
def hub_setup(name: str, body: ConfirmBody, request: Request):
    """Download & Install: the engine's environment (if missing), then its weights (if missing), as one cancellable job."""
    if not body.confirm:
        raise HTTPException(status_code=400, detail='explicit user confirmation is required before downloading and installing')
    spec = _local_engine(name)
    busy = _busy(request, name)
    if busy:
        raise HTTPException(status_code=409, detail=f'{spec.title} is already being set up ({busy["label"]})')
    return request.app.state.jobs.start(
        'engine_setup',
        f'Download & install {spec.title}',
        lambda log, cancel_event: engine_ops.setup_engine_task(name, log, cancel_event),
        meta={'engine': name},
    )


@router.post('/api/hub/engines/{name}/install')
def hub_install(name: str, body: ConfirmBody, request: Request):
    if not body.confirm:
        raise HTTPException(status_code=400, detail='explicit user confirmation is required before installing an engine')
    try:
        spec = specs.find(name)
    except SystemExit as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    jobs = request.app.state.jobs
    return jobs.start(
        'engine_install',
        f'Install {spec.title}',
        lambda log, cancel_event: engine_ops.install_engine_task(name, log, cancel_event),
        meta={'engine': name},
    )


@router.post('/api/hub/engines/{name}/download')
def hub_download(name: str, body: ConfirmBody, request: Request):
    if not body.confirm:
        raise HTTPException(status_code=400, detail='explicit user confirmation is required before downloading model weights')
    try:
        spec = specs.find(name)
    except SystemExit as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    jobs = request.app.state.jobs
    return jobs.start(
        'engine_download',
        f'Download {spec.title} weights',
        lambda log, cancel_event: engine_ops.download_models_task(name, log, cancel_event),
        meta={'engine': name},
    )


@router.post('/api/hub/engines/{name}/update')
def hub_update(name: str, request: Request):
    jobs = request.app.state.jobs
    return jobs.start(
        'engine_update', f'Update {name}', lambda log: engine_ops.update_engine_task(name, log), meta={'engine': name}
    )


@router.post('/api/hub/engines/{name}/stop')
def hub_stop(name: str, request: Request):
    n = engine_client.stop(None if name == 'all' else name)
    _hub_changed(request, {'kind': 'engine_stop', 'engine': name})
    return {'ok': True, 'stopped': n}


@router.delete('/api/hub/engines/{name}/weights')
def hub_delete_weights(name: str, request: Request, include_legacy_hf: bool = False):
    """Free the space an engine's model files take (folders the user named are kept; see delete_engine_weights)."""
    spec = _local_engine(name)
    _not_busy(request, spec)
    try:
        res = engine_ops.delete_engine_weights(name, include_legacy_hf=include_legacy_hf, spec=spec)
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    _hub_changed(request, {'kind': 'engine_weights_delete', 'engine': name})
    return {'ok': True, **res}


@router.delete('/api/hub/engines/{name}')
def hub_remove(name: str, request: Request, include_weights: bool = False, include_legacy_hf: bool = False):
    if not include_weights:
        try:
            manage.remove(name, yes=True)
        except SystemExit as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        _hub_changed(request, {'kind': 'engine_remove', 'engine': name})
        return {'ok': True}
    spec = _local_engine(name)  # read before the engine's own copy of its description goes
    _not_busy(request, spec)
    venv_removed = False
    try:
        manage.remove(name, yes=True)
        venv_removed = True
    except SystemExit:  # not installed: only its weights to delete
        pass
    try:
        weights = engine_ops.delete_engine_weights(name, include_legacy_hf=include_legacy_hf, spec=spec)
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    finally:
        _hub_changed(request, {'kind': 'engine_remove', 'engine': name, 'include_weights': True})
    return {'ok': True, 'venv_removed': venv_removed, 'weights': weights}


@router.get('/api/hub/storage')
def hub_storage():
    summary = engine_ops.storage_summary()
    with contextlib.suppress(OSError):  # so "Open folder" shows the (empty) models folder on a fresh install
        os.makedirs(summary['models_root'], exist_ok=True)
    return summary


@router.post('/api/hub/audition')
def hub_audition(body: AuditionBody, request: Request):
    text = (body.text or '').strip()
    if not text:
        raise HTTPException(status_code=400, detail='enter sample text to audition')
    jobs = request.app.state.jobs
    return jobs.start(
        'audition',
        f'Audition {body.engine}',
        lambda log: engine_ops.audition_task(body.engine, text, body.settings, body.seed, log),
        meta={'engine': body.engine},
    )


def _provider_env_vars(name):
    env_vars = ()
    try:
        spec = specs.find(name)
        env_vars = tuple(spec.auth.get('env_vars') or [])
    except SystemExit:
        for item in specs.registry_previews():
            if item.get('name') == name:
                env_vars = tuple((item.get('auth') or {}).get('env_vars') or [])
                break
    return env_vars


@router.get('/api/hub/providers/{name}/status')
def provider_status(name: str):
    return secrets.provider_status(name, _provider_env_vars(name))


@router.post('/api/hub/providers/{name}/secret')
def save_provider_secret(name: str, body: SecretBody, request: Request):
    try:
        backend = secrets.set_secret(name, body.api_key, _provider_env_vars(name))
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if body.consent:
        secrets.save_preferences({'cloud_consent': {name: True}})
    _hub_changed(request, {'kind': 'provider_secret', 'provider': name})
    return {'ok': True, 'storage': backend, 'status': provider_status(name)}


@router.delete('/api/hub/providers/{name}/secret')
def clear_provider_secret(name: str, request: Request):
    secrets.delete_secret(name)
    _hub_changed(request, {'kind': 'provider_secret', 'provider': name})
    return {'ok': True, 'status': provider_status(name)}


@router.post('/api/hub/providers/{name}/consent')
def set_provider_consent(name: str, body: ConsentBody, request: Request):
    prefs = secrets.save_preferences({'cloud_consent': {name: bool(body.consent)}})
    _hub_changed(request, {'kind': 'provider_consent', 'provider': name})
    return {'ok': True, 'consent': bool(prefs['cloud_consent'].get(name))}


@router.post('/api/hub/providers/{name}/test')
def test_provider(name: str, body: TestProviderBody):
    try:
        return engine_ops.test_provider_connection(name, api_key=body.api_key)
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.get('/api/presets')
def get_presets():
    return {'presets': presets.list_presets()}


@router.post('/api/presets')
def post_preset(body: PresetBody):
    try:
        rec = presets.save_preset(
            name=body.name,
            engine=body.engine,
            settings=body.settings,
            seed=body.seed,
            description=body.description,
            tags=body.tags,
            preset_id=body.id,
        )
        return {'preset': rec}
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.delete('/api/presets/{preset_id}')
def remove_preset(preset_id: str):
    try:
        presets.delete_preset(preset_id)
        return {'ok': True}
    except SystemExit as e:
        raise HTTPException(status_code=404, detail=str(e)) from None


@router.get('/api/preferences')
def get_preferences():
    return secrets.load_preferences()


def _models_dir_value(value):
    """The `models_dir` preference to store: an absolute folder (made if missing; '~' is expanded), or None to go back
    to the default (~/.tts-takes/models)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail='models_dir must be a folder path, or null for the default')
    path = os.path.expanduser(value.strip())
    if not os.path.isabs(path):
        raise HTTPException(status_code=400, detail=f'models_dir must be an absolute path (or start with ~): {value}')
    path = os.path.abspath(path)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as e:
        raise HTTPException(status_code=400, detail=f'cannot use {path} for model files: {e}') from None
    return path


@router.patch('/api/preferences')
def patch_preferences(body: dict):
    body = dict(body or {})
    if 'models_dir' in body:  # Settings → Model Storage; engine processes started after this look there
        body['models_dir'] = _models_dir_value(body['models_dir'])
    prefs = secrets.save_preferences(body)
    engine_ops.invalidate_hub_cache()  # cloud consent and the models folder are part of the hub payload
    return prefs


@router.get('/api/jobs')
def get_jobs(request: Request, project_id: str | None = None):
    return {'jobs': request.app.state.jobs.list(project_id=project_id)}


@router.post('/api/jobs/{job_id}/cancel')
def cancel_job(job_id: str, request: Request):
    try:
        job = request.app.state.jobs.cancel(job_id)
    except JobNotCancellable as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    if job is None:
        raise HTTPException(status_code=404, detail=f'no job {job_id}')
    return {'ok': True, 'job': job}


@router.get('/api/doctor')
def get_doctor():
    engines = engine_ops.list_hub_engines()
    runnable = [e for e in engines if e['runnable']]
    return {
        'version': sys.modules['tts_takes'].__version__,
        'python': sys.version.split()[0],
        'home': specs.home(),
        'projects_file': projects.list_file(),
        'project_count': len(projects.load()),
        'running_engines': engine_client.running(),
        'engines': [
            {
                'name': e['name'],
                'title': e['title'],
                'provider_type': e['provider_type'],
                'installed': e['installed'],
                'models_ready': e['models_ready'],
                'configured': e['auth_status']['configured'] if e.get('auth_status') else None,
                'running': e['running'],
            }
            for e in runnable
        ],
    }
