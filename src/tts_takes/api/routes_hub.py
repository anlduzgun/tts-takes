"""Model Hub, Cloud Credentials (Keychain/env), Global Presets, Preferences, Jobs, and Doctor endpoints."""

import os
import sys

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import engine_client, manage, presets, projects, secrets, specs
from ..project import Project
from . import engine_ops

router = APIRouter()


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
    return {'engines': engine_ops.list_hub_engines(proj), 'home': specs.home()}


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
        'engine_install', f'Install {spec.title}', lambda log: engine_ops.install_engine_task(name, log), meta={'engine': name}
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
        lambda log: engine_ops.download_models_task(name, log),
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
    request.app.state.bus.publish('hub_changed', {'kind': 'engine_stop', 'engine': name})
    return {'ok': True, 'stopped': n}


@router.delete('/api/hub/engines/{name}')
def hub_remove(name: str, request: Request):
    try:
        manage.remove(name, yes=True)
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    request.app.state.bus.publish('hub_changed', {'kind': 'engine_remove', 'engine': name})
    return {'ok': True}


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


@router.get('/api/hub/providers/{name}/status')
def provider_status(name: str):
    env_vars = ()
    try:
        spec = specs.find(name)
        env_vars = tuple(spec.auth.get('env_vars') or [])
    except SystemExit:
        for item in specs.registry_previews():
            if item.get('name') == name:
                env_vars = tuple((item.get('auth') or {}).get('env_vars') or [])
                break
    return secrets.provider_status(name, env_vars)


@router.post('/api/hub/providers/{name}/secret')
def save_provider_secret(name: str, body: SecretBody, request: Request):
    try:
        backend = secrets.set_secret(name, body.api_key)
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if body.consent:
        secrets.save_preferences({'cloud_consent': {name: True}})
    request.app.state.bus.publish('hub_changed', {'kind': 'provider_secret', 'provider': name})
    return {'ok': True, 'storage': backend, 'status': provider_status(name)}


@router.delete('/api/hub/providers/{name}/secret')
def clear_provider_secret(name: str, request: Request):
    secrets.delete_secret(name)
    request.app.state.bus.publish('hub_changed', {'kind': 'provider_secret', 'provider': name})
    return {'ok': True, 'status': provider_status(name)}


@router.post('/api/hub/providers/{name}/consent')
def set_provider_consent(name: str, body: ConsentBody, request: Request):
    prefs = secrets.save_preferences({'cloud_consent': {name: bool(body.consent)}})
    request.app.state.bus.publish('hub_changed', {'kind': 'provider_consent', 'provider': name})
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


@router.patch('/api/preferences')
def patch_preferences(body: dict):
    return secrets.save_preferences(body)


@router.get('/api/jobs')
def get_jobs(request: Request, project_id: str | None = None):
    return {'jobs': request.app.state.jobs.list(project_id=project_id)}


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
