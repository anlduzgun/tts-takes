"""Model Hub inspection, UI-driven engine installation/downloads (with SSE logs), and voice auditions."""

import hashlib
import json
import os
import secrets as pysecrets
import shutil
import subprocess
import urllib.request

from .. import engine_client, manage, models, secrets, specs
from ..generate import _load_builtin_engine, engine_python, list_voices, synth_single

KOKORO_LANG = {
    'a': 'American English',
    'b': 'British English',
    'e': 'Spanish',
    'f': 'French',
    'h': 'Hindi',
    'i': 'Italian',
    'j': 'Japanese',
    'p': 'Portuguese',
    'z': 'Mandarin',
}


def auditions_dir():
    d = os.path.join(specs.home(), 'auditions')
    os.makedirs(d, exist_ok=True)
    return d


def _kokoro_voice_meta(voices):
    meta = {}
    for v in voices:
        if len(v) >= 2 and v[0] in KOKORO_LANG:
            gender = 'Female' if v[1] == 'f' else ('Male' if v[1] == 'm' else '')
            meta[v] = f'{KOKORO_LANG[v[0]]}' + (f' · {gender}' if gender else '')
    return meta


def _voice_meta(spec, voices):
    if spec.name == 'kokoro':
        return _kokoro_voice_meta(voices)
    if spec.name == 'gemini-tts':
        try:
            eng = _load_builtin_engine(spec)
            mod = __import__(eng.__class__.__module__, fromlist=['VOICE_META'])
            return dict(getattr(mod, 'VOICE_META', {}))
        except Exception:
            return {}
    return {}


def _models_state(spec, py=None):
    """Inspect whether a local engine's model weights are already present on disk."""
    if spec.provider_type == 'cloud' or not spec.models:
        return True, [], None
    plain = spec.model_files()
    if plain:
        d = spec.model_dir()
        miss = models.missing(spec)
        return len(miss) == 0, miss, d
    hf = spec.models.get('hf_repo')
    if hf:
        files = list(spec.models.get('files') or [])
        if py and files:
            try:
                r = subprocess.run(
                    [
                        py,
                        '-c',
                        'import sys, json; from huggingface_hub import try_to_load_from_cache as t;'
                        'print(all(isinstance(t(sys.argv[1], f, revision=sys.argv[3] or None), str) '
                        'for f in json.loads(sys.argv[2])))',
                        hf,
                        json.dumps(files),
                        spec.models.get('revision') or '',
                    ],
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                ready = r.stdout.strip() == 'True'
                miss = [] if ready else [{'file': hf, 'size': spec.models.get('size', '?')}]
                return ready, miss, '~/.cache/huggingface/hub'
            except Exception:
                pass
        return False, [{'file': hf, 'size': spec.models.get('size', '?')}], '~/.cache/huggingface/hub'
    return True, [], None


def list_hub_engines(project=None):
    """Unified Model Hub payload: all runnable local + cloud engines plus curated catalog previews."""
    running_procs = engine_client.running()
    out = []
    seen = set()

    for name in specs.known():
        seen.add(name)
        s = specs.find(name)
        is_cloud = s.provider_type == 'cloud'
        is_builtin = s.runtime.get('kind') == 'builtin'
        py = None
        installed = False
        if is_builtin:
            installed = True
        else:
            try:
                py = engine_python(project, name)
                installed = True
            except SystemExit:
                installed = False

        mine = [p for p in running_procs if p.get('engine') == name]
        models_ready, missing_models, model_dir = _models_state(s, py) if installed else (False, s.model_files(), s.model_dir())
        if not installed and s.models.get('hf_repo') and not missing_models:
            missing_models = [{'file': s.models['hf_repo'], 'size': s.models.get('size', '?')}]

        voices = list_voices(project, name) if installed and s.voices == 'list' else []
        auth_status = None
        if is_cloud:
            env_vars = tuple(s.auth.get('env_vars') or [])
            auth_status = secrets.provider_status(name, env_vars)
            availability = 'ready' if auth_status['configured'] else 'needs_key'
        else:
            availability = 'installed' if installed else 'installable'

        out.append(
            {
                'name': s.name,
                'title': s.title,
                'provider_type': s.provider_type,
                'availability': availability,
                'runnable': True,
                'installed': installed,
                'builtin': is_builtin,
                'running': bool(mine),
                'running_pids': [p['pid'] for p in mine],
                'models_ready': models_ready,
                'missing_models': missing_models,
                'model_dir': model_dir,
                'venv_dir': manage.engine_dir(name) if manage.venv_python(name) else None,
                'about': s.about,
                'languages': s.languages,
                'license': s.license,
                'specs': s.specs,
                'auth': s.auth,
                'auth_status': auth_status,
                'capabilities': {
                    'deterministic': s.deterministic,
                    'seed': not s.deterministic,
                    'timings': s.timed,
                    'phonemes': s.phonemes,
                    'voices': s.voices,
                    'reference_from': s.reference_from,
                    'style_prompt': s.style_prompt,
                },
                'defaults': s.defaults,
                'controls': s.controls,
                'voices': voices,
                'voice_meta': _voice_meta(s, voices),
            }
        )

    for item in specs.registry_previews():
        if item.get('name') in seen:
            continue
        auth = item.get('auth') or {}
        auth_status = None
        if item.get('provider_type') == 'cloud' and auth.get('env_vars'):
            auth_status = secrets.provider_status(item['name'], tuple(auth['env_vars']))
        out.append(
            {
                **item,
                'runnable': False,
                'installed': False,
                'builtin': False,
                'running': False,
                'running_pids': [],
                'models_ready': False,
                'missing_models': [],
                'model_dir': None,
                'venv_dir': None,
                'auth_status': auth_status,
                'capabilities': {},
                'defaults': {},
                'controls': {},
                'voices': [],
                'voice_meta': {},
            }
        )
    return out


def _run_stream(cmd, log, step_progress=None):
    log('$ ' + ' '.join(cmd), progress=step_progress)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    assert proc.stdout is not None
    for line in proc.stdout:
        s = line.strip()
        if s:
            log(s)
    rc = proc.wait()
    if rc != 0:
        raise SystemExit(f'command failed (exit {rc}): {" ".join(cmd)}')


def install_engine_task(name, log):
    """Install a catalog local engine into ~/.tts-takes/engines/<name>/venv with streamed logs."""
    folder, _ = manage._source(name)
    spec = specs.read(folder)
    if spec.runtime.get('kind', 'python') != 'python':
        raise SystemExit(f'{name} does not require a separate Python environment')
    target = manage.engine_dir(spec.name)
    if os.path.exists(os.path.join(target, 'engine.toml')):
        raise SystemExit(f'{spec.name} is already installed')
    uv = manage._uv()
    log(f'Copying {spec.title} adapter into {target}', progress=5)
    shutil.copytree(folder, target, ignore=manage.IGNORE, dirs_exist_ok=True)
    try:
        venv = os.path.join(target, 'venv')
        _run_stream(
            [uv, 'venv', '--quiet', '--allow-existing', '--python', str(spec.runtime.get('python', '3.11')), venv], log, 20
        )
        py = manage.venv_python(spec.name) or os.path.join(venv, 'bin', 'python')
        _run_stream(
            [uv, 'pip', 'install', '--python', py, '-e', manage.engine_source(), *spec.runtime.get('packages', [])],
            log,
            45,
        )
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    manage._forget()
    log(f'{spec.title} installed and ready.', progress=100)
    return {'engine': spec.name, 'target': target}


def update_engine_task(name, log):
    target = manage.engine_dir(name)
    if not os.path.exists(os.path.join(target, 'engine.toml')):
        raise SystemExit(f'{name} is not installed yet')
    engine_client.stop(name)
    src = specs.catalog_folder(name)
    if src:
        for f in sorted(os.listdir(src)):
            a, b = os.path.join(src, f), os.path.join(target, f)
            if os.path.isfile(a):
                shutil.copy2(a, b)
    manage._forget()
    spec = specs.find(name)
    uv = manage._uv()
    py = manage.venv_python(name)
    if not py:
        raise SystemExit(f'{name}: venv missing; reinstall the engine')
    _run_stream(
        [uv, 'pip', 'install', '--python', py, '--upgrade', '-e', manage.engine_source(), *spec.runtime.get('packages', [])],
        log,
        40,
    )
    log(f'{spec.title} updated.', progress=100)
    return {'engine': name}


def download_models_task(name, log):
    """Download missing model weights after explicit UI confirmation, streaming progress."""
    spec = specs.find(name)
    plain = spec.model_files()
    if plain:
        need = models.missing(spec)
        if not need:
            log('All model files are already downloaded.', progress=100)
            return {'engine': name, 'downloaded': 0}
        d = spec.model_dir()
        os.makedirs(d, exist_ok=True)
        for idx, f in enumerate(need):
            url = models._url(spec, f)
            dst = os.path.join(d, f['file'])
            tmp = dst + '.part'
            h = hashlib.sha256()
            log(f'Downloading {f["file"]} ({f.get("size", "?")})...', progress=int(idx * 100 / len(need)))
            try:
                with urllib.request.urlopen(url) as r, open(tmp, 'wb') as out:
                    total = int(r.headers.get('Content-Length') or 0)
                    done = 0
                    last_pct = -1
                    for chunk in iter(lambda: r.read(1 << 20), b''):
                        h.update(chunk)
                        out.write(chunk)
                        done += len(chunk)
                        if total:
                            pct = int(((idx + done / total) / len(need)) * 100)
                            if pct != last_pct and pct % 2 == 0:
                                log(f'{f["file"]}: {done / 1e6:.1f} / {total / 1e6:.1f} MB', progress=pct)
                                last_pct = pct
            except BaseException:
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise
            if f.get('sha256') and h.hexdigest() != f['sha256']:
                os.remove(tmp)
                raise SystemExit(f'{f["file"]}: SHA-256 checksum mismatch; deleted downloaded file.')
            os.replace(tmp, dst)
        log(f'{spec.title} model files verified and ready.', progress=100)
        return {'engine': name, 'downloaded': len(need)}

    if spec.models.get('hf_repo'):
        py = engine_python(None, name)
        proc = engine_client.Engine(name, spec, py, {})
        log(f'Starting {spec.title} to fetch weights from {spec.models["hf_repo"]}...', progress=15)
        r = proc.call('load', on_log=lambda m: log(m), on_ask=lambda _q: True)
        log(f'{spec.title} weights ready ({r["seconds"]:.1f}s).', progress=100)
        return {'engine': name, 'loaded': True}

    log('No separate model download required.', progress=100)
    return {'engine': name, 'downloaded': 0}


def test_provider_connection(name, api_key=None):
    spec = specs.find(name)
    if name == 'gemini-tts':
        eng = _load_builtin_engine(spec)
        mod = __import__(eng.__class__.__module__, fromlist=['test_connection'])
        return mod.test_connection(api_key=api_key)
    return {'ok': False, 'error': f'Connection test is not implemented yet for "{name}".', 'models': []}


def audition_cache_key(engine, text, settings, seed):
    """sha256 over a canonical JSON of everything that determines an audition's audio."""
    settings = dict(settings or {})
    payload = {
        'engine': engine,
        'voice': settings.get('voice'),
        'model': settings.get('model'),
        'text': text,
        'settings': settings,
        'seed': seed,
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'), default=str)
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


def audition_task(engine, text, settings, seed, log):
    spec = specs.find(engine)
    if spec.provider_type == 'cloud':
        prefs = secrets.load_preferences()
        if not prefs.get('cloud_consent', {}).get(engine):
            raise SystemExit(f'Cloud privacy consent is required before using {spec.title}.')
    # A random-seed audition of a non-deterministic engine is meant to sound different each time: don't cache it.
    cacheable = seed is not None or spec.deterministic
    if not cacheable:
        clip_id = f'aud_{pysecrets.token_hex(4)}'
        filename = f'{clip_id}.wav'
    else:
        key = audition_cache_key(engine, text, settings, seed)
        clip_id = f'aud_{key[:16]}'
        filename = f'{key}.wav'
    out_path = os.path.join(auditions_dir(), filename)
    meta_path = out_path[:-4] + '.json'
    if cacheable and os.path.isfile(out_path) and os.path.isfile(meta_path):
        try:
            with open(meta_path, encoding='utf-8') as f:
                cached = json.load(f)
        except (OSError, ValueError):
            cached = None
        if isinstance(cached, dict):
            log(f'cached: same engine, voice, text, settings and seed as an earlier audition ({filename})')
            return cached
    rec = synth_single(
        project=None,
        engine=engine,
        text=text,
        settings=settings or {},
        seed=seed,
        out_path=out_path,
        label=f'audition:{engine}',
        by='audition',
        log=log,
    )
    result = {'id': clip_id, 'file': filename, 'url': f'/api/auditions/{filename}', **rec}
    if cacheable:
        tmp = meta_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(result, f, indent=1, ensure_ascii=False, default=str)
            f.write('\n')
        os.replace(tmp, meta_path)
    return result
