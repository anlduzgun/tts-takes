"""Model Hub inspection, UI-driven engine installation/downloads (with SSE logs), and voice auditions.

Model files live in the central model store (`specs.models_root()`, one folder per engine; Hugging Face models in
`<root>/<engine>/<owner>--<repo>`), but earlier downloads in the legacy folders (~/.cache/tts-takes/<engine>, the
Hugging Face cache) are found and reused, never fetched again. Download & Install (`setup_engine_task`) makes the
engine's environment and fetches its weights in one cancellable job; `delete_engine_weights` frees the space again.
"""

import contextlib
import hashlib
import importlib.util
import json
import os
import platform
import queue
import re
import secrets as pysecrets
import shutil
import stat
import subprocess
import sys
import threading
import time
import zipfile

from .. import engine_client, manage, models, secrets, specs
from ..generate import _load_builtin_engine, engine_python, list_voices, synth_single
from .events import JobCancelled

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
    if spec.name == 'piper':
        return _piper_voice_meta(spec, voices)
    if spec.name == 'qwen3-tts':
        meta = adapter_constants(spec).get('VOICE_META') or {}
        return {v: meta[v] for v in voices if v in meta}
    return {}


_ADAPTER_META_PREFIX = '_tts_takes_meta_'
_adapter_failed = {}  # module name -> (path, mtime) of an adapter that could not be loaded here (not tried again)


def adapter_constants(spec):
    """The public constants (UPPER_CASE names, e.g. VOICES, VOICE_META) of an engine's adapter module, read in this
    process without starting the engine. The adapter is loaded by file path under a name of its own
    (`_tts_takes_meta_<engine>`, never as `adapter`), once per version of the file. {} if it cannot be loaded here
    (its imports may belong to the engine's own environment) or for any other reason."""
    try:
        mod_name = (spec.adapter or '').partition(':')[0]
        if not spec.folder or not mod_name:
            return {}
        path = os.path.join(spec.folder, mod_name.replace('.', os.sep) + '.py')
        unique = _ADAPTER_META_PREFIX + re.sub(r'[^A-Za-z0-9_]', '_', spec.name)
        stamp = (path, os.stat(path).st_mtime_ns)
        module = sys.modules.get(unique)
        if module is None or getattr(module, '_tts_takes_stamp', None) != stamp:
            if _adapter_failed.get(unique) == stamp:
                return {}
            loader_spec = importlib.util.spec_from_file_location(unique, path)
            module = importlib.util.module_from_spec(loader_spec)
            sys.modules[unique] = module
            try:
                loader_spec.loader.exec_module(module)
            except BaseException:
                sys.modules.pop(unique, None)
                _adapter_failed[unique] = stamp
                raise
            module._tts_takes_stamp = stamp
        return {k: v for k, v in vars(module).items() if k.isupper() and not k.startswith('_')}
    except (Exception, SystemExit):
        return {}


def _piper_voices(spec, project=None):
    """Piper's voices: the *.onnx files in its model folder (a directory listing, no engine process); while none is
    downloaded, the starter voices the adapter names, so the voice menu is never empty."""
    opts = project.engine_opts.get(spec.name, {}) if project else {}
    try:
        names = sorted(f[: -len('.onnx')] for f in os.listdir(spec.model_dir(opts)) if f.endswith('.onnx'))
    except (OSError, TypeError):
        names = []
    return names or list(adapter_constants(spec).get('DEFAULT_VOICES') or [])


def _piper_voice_meta(spec, voices):
    """The adapter's description of each voice; for a voice it does not know, 'tr_TR · medium' from its file name
    (<lang>-<name>-<quality>)."""
    known = adapter_constants(spec).get('VOICE_META') or {}
    meta = {}
    for v in voices:
        parts = v.split('-')
        if v in known:
            meta[v] = known[v]
        elif len(parts) >= 3 and parts[0]:
            meta[v] = f'{parts[0]} · {parts[-1]}'
    return meta


def hf_hub_dir():
    """The Hugging Face cache folder, found the way huggingface_hub finds it (without importing it)."""
    env = os.environ
    hub = env.get('HF_HUB_CACHE') or env.get('HUGGINGFACE_HUB_CACHE')
    if not hub:
        cache = env.get('XDG_CACHE_HOME') or os.path.join('~', '.cache')
        hub = os.path.join(env.get('HF_HOME') or os.path.join(cache, 'huggingface'), 'hub')
    return os.path.abspath(os.path.expanduser(hub))


def hf_files_cached(repo, files, revision=None):
    """Whether every file of a Hugging Face model is in the cache, looked up on disk
    (hub/models--<owner>--<repo>/snapshots/<revision>/<file>): no subprocess, no huggingface_hub import.
    Without a revision, any one snapshot holding all the files counts."""
    files = list(files or [])
    if not files:
        return False
    repo_dir = os.path.join(hf_hub_dir(), 'models--' + repo.replace('/', '--'))
    snaps = os.path.join(repo_dir, 'snapshots')
    if revision and re.fullmatch(r'[0-9a-f]{40}', revision):
        return all(os.path.isfile(os.path.join(snaps, revision, f)) for f in files)
    if revision:
        candidates = [revision]
        try:  # a branch or tag name: refs/<name> holds the commit its snapshot folder is named after
            with open(os.path.join(repo_dir, 'refs', revision), encoding='utf-8') as f:
                candidates.append(f.read().strip())
        except OSError:
            pass
    else:
        try:
            candidates = sorted(os.listdir(snaps))
        except OSError:
            return False
    # exists() follows the snapshot's links into blobs/, so a half-finished download does not count
    return any(c and all(os.path.exists(os.path.join(snaps, c, f)) for f in files) for c in candidates)


def hf_repo_cache_dir(repo):
    """The Hugging Face cache's folder for a model (hub/models--<owner>--<repo>)."""
    return os.path.join(hf_hub_dir(), 'models--' + repo.replace('/', '--'))


def _hf_complete(folder, files):
    """Whether a folder holds a whole Hugging Face model: every file the description lists (with none listed: anything
    at all)."""
    if not folder or not os.path.isdir(folder):
        return False
    if files:
        return all(os.path.exists(os.path.join(folder, f)) for f in files)
    with os.scandir(folder) as it:
        return any(not e.name.startswith('.') for e in it)


def hf_ready_dir(spec, options=None):
    """Where a Hugging Face engine's model is complete, looked up on disk: the folder the user named (config
    `model_dir` or the description's environment variable; the adapter then reads only that one), else the central
    store (`hf_local_dir()`), else the Hugging Face cache (an earlier download, reused as it is: the hub folder is
    returned). None if it is nowhere yet."""
    repo = spec.models.get('hf_repo')
    if not repo:
        return None
    files = list(spec.models.get('files') or [])
    explicit = spec.explicit_model_dir(options)
    if explicit:
        return explicit if _hf_complete(explicit, files) else None
    central = spec.hf_local_dir()
    if _hf_complete(central, files):
        return central
    if hf_files_cached(repo, files, spec.models.get('revision')):
        return hf_hub_dir()
    return None


def download_dir_for(spec, options=None):
    """The folder Download & Install puts an engine's weights into: plain files go to `spec.download_dir()`, a Hugging
    Face model to the folder the user named or `<models>/<engine>/<owner>--<repo>`. None for engines without model
    files (and cloud or built-in ones)."""
    if spec.provider_type == 'cloud' or spec.runtime.get('kind') == 'builtin':
        return None
    if spec.model_files():
        return spec.download_dir(options)
    if spec.models.get('hf_repo'):
        return spec.explicit_model_dir(options) or spec.hf_local_dir()
    return None


def _models_state(spec, options=None):
    """(ready, missing [{file, size}], folder) for a local engine's model weights, looked up on disk only. The folder
    is where they were found, or where they will be downloaded to."""
    if spec.provider_type == 'cloud' or not spec.models:
        return True, [], None
    plain = spec.model_files()
    if plain:
        d = spec.model_dir(options)
        miss = models.missing(spec, options)
        return len(miss) == 0, miss, d
    hf = spec.models.get('hf_repo')
    if hf:
        where = hf_ready_dir(spec, options)
        if where:
            return True, [], where
        return False, [{'file': hf, 'size': spec.models.get('size', '?')}], download_dir_for(spec, options)
    return True, [], None


# --- disk usage -------------------------------------------------------------------------------------------------------

DU_TTL = 60.0  # seconds a folder's size is reused: environments hold tens of thousands of files, and the hub is polled
_du_cache = {}  # absolute path -> (expires, bytes)
_du_lock = threading.Lock()


def _entry_bytes(st):
    """Bytes a file takes on disk (allocated blocks where the system says, else its length)."""
    blocks = getattr(st, 'st_blocks', None)
    if blocks is None:
        return st.st_size
    return blocks * 512 or st.st_size  # 0 blocks for a non-empty file: not written out yet, or kept inline


def _scan_bytes(path, follow_files=False):
    try:
        top = os.stat(path)  # the folder itself may be a link (a models folder on another disk)
    except OSError:
        return 0
    if not stat.S_ISDIR(top.st_mode):
        return _entry_bytes(top)
    total, seen, todo = 0, set(), [path]
    while todo:
        try:
            it = os.scandir(todo.pop())
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        todo.append(e.path)
                        continue
                    if follow_files and e.is_symlink():
                        if e.is_dir(follow_symlinks=True):
                            continue  # never follow directory symlinks (avoids cycles)
                        st = e.stat(follow_symlinks=True)
                    else:
                        st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if follow_files or st.st_nlink > 1:  # hard links (uv) or symlinked blobs (HF cache): counted once
                    key = (st.st_dev, st.st_ino)
                    if key in seen:
                        continue
                    seen.add(key)
                total += _entry_bytes(st)
    return total


def dir_bytes(path, fresh=False, follow_files=False):
    """Bytes the files under `path` take on disk (hard links counted once; file symlinks followed only when
    `follow_files=True`, e.g. Hugging Face's content-addressed blob cache); 0 if missing.
    Reused for DU_TTL seconds unless `fresh`; invalidate_hub_cache() forgets every size."""
    if not path:
        return 0
    path = os.path.abspath(path)
    key = (path, bool(follow_files))
    if not fresh:
        with _du_lock:
            hit = _du_cache.get(key)
            if hit and hit[0] > time.monotonic():
                return hit[1]
    n = _scan_bytes(path, follow_files=follow_files)
    with _du_lock:
        _du_cache[key] = (time.monotonic() + DU_TTL, n)
    return n


def _local_python(spec):
    """Whether an engine runs locally in an environment of its own (not in the cloud, not built in)."""
    return spec.provider_type != 'cloud' and spec.runtime.get('kind', 'python') == 'python'


def weights_info(spec, options=None):
    """{weights_path, weights_location, weights_bytes, complete}: where an engine's model files are and how much space
    they take. `weights_location` is the first of: 'custom' (a folder the user named, or the description insists on),
    'central' (the engine's folder in the model store, all of it: it may hold several models or extra voices),
    'legacy_cache' (plain files downloaded by an earlier version to ~/.cache/tts-takes/<engine>), 'hf_cache' (the
    model's folder in the Hugging Face cache) or 'none'. `complete`: every file the description lists is there."""
    out = {'weights_path': None, 'weights_location': 'none', 'weights_bytes': 0, 'complete': False}
    if spec.provider_type == 'cloud' or spec.runtime.get('kind') == 'builtin':
        return out
    plain = spec.model_files()
    repo = spec.models.get('hf_repo')
    files = list(spec.models.get('files') or []) if repo else []
    if not plain and not repo:
        out['complete'] = True  # nothing to download

    def found(path, location, complete, size=None):
        return {
            'weights_path': path,
            'weights_location': location,
            'weights_bytes': dir_bytes(path, follow_files=True) if size is None else size,
            'complete': bool(complete),
        }

    custom = spec.explicit_model_dir(options) or spec.described_model_dir()
    if custom:
        n = dir_bytes(custom, follow_files=True)
        if n:
            return found(custom, 'custom', spec.weights_in(custom) if plain else _hf_complete(custom, files), n)
    central = spec.central_model_dir()
    n = dir_bytes(central, follow_files=True)
    if n:
        return found(central, 'central', spec.weights_in(central) if plain else _hf_complete(spec.hf_local_dir(), files), n)
    if plain:
        legacy = spec.legacy_model_dir()
        n = dir_bytes(legacy, follow_files=True) if legacy else 0
        if n:
            return found(legacy, 'legacy_cache', spec.weights_in(legacy), n)
    elif repo:
        cached = hf_repo_cache_dir(repo)
        if os.path.isdir(cached):
            return found(cached, 'hf_cache', hf_files_cached(repo, files, spec.models.get('revision')))
    return out


def engine_disk_usage(spec, project=None):
    """{venv_bytes, venv_path, weights_bytes, weights_path, weights_location} of a local engine (zeros for cloud and
    built-in ones). The environment is ~/.tts-takes/engines/<engine>/venv; see weights_info for the weights."""
    if not _local_python(spec):
        return {'venv_bytes': 0, 'venv_path': None, 'weights_bytes': 0, 'weights_path': None, 'weights_location': 'none'}
    opts = project.engine_opts.get(spec.name, {}) if project else {}
    venv = os.path.join(manage.engine_dir(spec.name), 'venv')
    w = weights_info(spec, opts)
    has_venv = os.path.isdir(venv)
    return {
        'venv_bytes': dir_bytes(venv) if has_venv else 0,
        'venv_path': venv if has_venv else None,
        'weights_bytes': w['weights_bytes'],
        'weights_path': w['weights_path'],
        'weights_location': w['weights_location'],
    }


KOKORO_VOICES_FILE = 'voices-v1.0.bin'
_kokoro_voices_cache = {}  # (path, mtime_ns) -> voice names


def kokoro_voices_on_disk(spec, project=None):
    """Kokoro's voice names read straight from its voices file (a zip of one .npy per voice): no numpy, and no engine
    process started just to list them. [] while the file is not downloaded; None if it cannot be read this way."""
    opts = project.engine_opts.get(spec.name, {}) if project else {}
    d = spec.model_dir(opts)
    if not d:
        return None
    path = os.path.join(d, KOKORO_VOICES_FILE)
    try:
        key = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return []
    if key not in _kokoro_voices_cache:
        try:
            with zipfile.ZipFile(path) as zf:
                names = sorted(n[:-4] for n in zf.namelist() if n.endswith('.npy'))
        except (OSError, zipfile.BadZipFile):
            return None
        _kokoro_voices_cache.clear()  # one file at a time is all anyone has
        _kokoro_voices_cache[key] = names
    return list(_kokoro_voices_cache[key])


def _engine_voices(project, spec):
    """The voice names the hub shows, found without starting an engine process where that can be done: Kokoro's from
    its voices file, Piper's from its model folder, Qwen3-TTS's built-in speakers from its adapter's constants."""
    if spec.name == 'kokoro':
        voices = kokoro_voices_on_disk(spec, project)
        if voices is not None:
            return voices
    if spec.name == 'piper':
        return _piper_voices(spec, project)
    if spec.name == 'qwen3-tts':
        return list(adapter_constants(spec).get('VOICES') or [])
    return list_voices(project, spec.name)


HUB_TTL = 5.0  # seconds the slow part of the Model Hub payload (environments, model files, voices, keys) is reused
_hub_cache = {}  # key -> (expires, engines without their live `running` fields)
_hub_lock = threading.Lock()


def invalidate_hub_cache():
    """Forget the cached Model Hub payload; called by whatever changes it (install, download, update, remove, stop,
    key, consent), so the page never shows the state from before its own action. Folder sizes are forgotten too."""
    with _hub_lock:
        _hub_cache.clear()
    with _du_lock:
        _du_cache.clear()


def list_hub_engines(project=None):
    """Unified Model Hub payload: all runnable local + cloud engines plus curated catalog previews.

    What is slow to find out is reused for HUB_TTL seconds; which engines are in memory, and how much they hold, is
    read anew on every call."""
    key = (
        specs.home(),
        specs.models_root(),
        project.config_path if project else None,
        json.dumps(project.engine_opts if project else {}, sort_keys=True, default=str),
    )
    now = time.monotonic()
    with _hub_lock:
        hit = _hub_cache.get(key)
        base = hit[1] if hit and hit[0] > now else None
    if base is None:
        base = _hub_engines_static(project)
        with _hub_lock:
            _hub_cache[key] = (time.monotonic() + HUB_TTL, base)

    by_engine = {}
    for p in engine_client.running():
        by_engine.setdefault(p.get('engine'), []).append(p)
    out = []
    for e in base:
        mine = by_engine.get(e['name'], []) if e['runnable'] else []
        mem = [p['rss_mb'] for p in mine if p.get('rss_mb') is not None]
        out.append(
            {
                **e,
                'running': bool(mine),
                'running_pids': [p['pid'] for p in mine],
                'running_rss_mb': round(sum(mem), 1) if mem else None,
            }
        )
    return out


def _hub_engines_static(project=None):
    out = []
    seen = set()

    for name in specs.known():
        seen.add(name)
        s = specs.find(name)
        opts = project.engine_opts.get(name, {}) if project else {}
        is_cloud = s.provider_type == 'cloud'
        is_builtin = s.runtime.get('kind') == 'builtin'
        installed = False
        if is_builtin:
            installed = True
        else:
            try:
                engine_python(project, name)
                installed = True
            except SystemExit:
                installed = False

        # looked up on disk whether or not the environment is there: weights kept from before are not "missing"
        models_ready, missing_models, model_dir = _models_state(s, opts)
        du = engine_disk_usage(s, project)

        voices = _engine_voices(project, s) if installed and s.voices == 'list' else []
        auth_status = None
        if s.runtime.get('requires_apple_silicon') and not (sys.platform == 'darwin' and platform.machine() == 'arm64'):
            availability = 'apple_silicon_only'
        elif is_cloud:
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
                'runnable': availability != 'apple_silicon_only',
                'installed': installed,
                'builtin': is_builtin,
                'models_ready': models_ready,
                'missing_models': missing_models,
                'model_dir': model_dir,
                'venv_dir': manage.engine_dir(name) if manage.venv_python(name) else None,
                'weights_bytes': du['weights_bytes'],
                'venv_bytes': du['venv_bytes'],
                'weights_path': du['weights_path'],
                'weights_location': du['weights_location'],
                'download_dir': download_dir_for(s, opts),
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
                'models_ready': False,
                'missing_models': [],
                'model_dir': None,
                'venv_dir': None,
                'weights_bytes': 0,
                'venv_bytes': 0,
                'weights_path': None,
                'weights_location': 'none',
                'download_dir': None,
                'auth_status': auth_status,
                'capabilities': {},
                'defaults': {},
                'controls': {},
                'voices': [],
                'voice_meta': {},
            }
        )
    return out


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled('cancelled')


def _stop_process(proc):
    """Terminate a command, and kill it if it does not exit within five seconds."""
    with contextlib.suppress(OSError):
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()
        proc.wait()


def _run_cancellable(cmd, log, cancel_event=None, step_progress=None, on_line=None, tick=None, env=None, shown=None):
    """Run a command, logging every line it prints. As soon as `cancel_event` is set the command is stopped (terminate,
    then kill) and JobCancelled raised; a command that fails raises SystemExit. `on_line(text)` may return a progress
    for that line; `tick()` is called about five times a second while it runs (to report a download's size, say).
    `shown` is what the log says was run (default: the command)."""
    shown = ' '.join(shown or cmd)
    log('$ ' + shown, progress=step_progress)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=engine_client.local_env() if env is None else env,
    )
    lines = queue.Queue()

    def pump():  # read in a thread of its own, so a silent command can still be cancelled
        try:
            for line in proc.stdout:
                lines.put(line)
        except (OSError, ValueError):
            pass
        finally:
            lines.put(None)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    last_tick = time.monotonic()
    try:
        while True:
            _check_cancel(cancel_event)
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                line = ''
            if tick and time.monotonic() - last_tick >= 0.2:
                last_tick = time.monotonic()
                tick()
            if line is None:
                break
            s = line.strip()
            if s:
                log(s, progress=on_line(s) if on_line else None)
        rc = proc.wait()
    except BaseException:
        _stop_process(proc)
        raise
    finally:
        reader.join(timeout=1)
        if not reader.is_alive():
            with contextlib.suppress(OSError, ValueError):
                proc.stdout.close()
    _check_cancel(cancel_event)
    if rc != 0:
        raise SystemExit(f'command failed (exit {rc}): {shown}')


def _run_stream(cmd, log, step_progress=None):
    """Run a command, logging its output (not cancellable; see _run_cancellable)."""
    _run_cancellable(cmd, log, step_progress=step_progress)


def _install_environment(source, log, cancel_event=None, lo=0.0, hi=40.0):
    """Make an engine's environment: its folder ~/.tts-takes/engines/<name> (copied from `source`, a catalog folder;
    or `source` is that folder already, whose environment is missing), a venv made with uv, and tts-takes-engine plus
    the engine's packages installed into it. Progress goes from `lo` to `hi`. If it fails or is cancelled, what it made
    is removed again (the whole folder if it copied the description, else the new venv). Returns the installed spec."""
    spec = specs.read(source)
    if spec.runtime.get('kind', 'python') != 'python':
        raise SystemExit(f'{spec.name} does not require a separate Python environment')
    uv = manage._uv()
    span = hi - lo
    target = manage.engine_dir(spec.name)
    venv = os.path.join(target, 'venv')
    made_engine = not os.path.exists(os.path.join(target, 'engine.toml'))
    had_venv = os.path.exists(venv)
    try:
        if made_engine:
            log(f'Copying {spec.title} adapter into {target}', progress=lo + span * 0.125)
            shutil.copytree(source, target, ignore=manage.IGNORE, dirs_exist_ok=True)
        else:
            log(f'Using {target} (its environment is missing)', progress=lo + span * 0.125)
        _check_cancel(cancel_event)
        py_version = str(spec.runtime.get('python', '3.11'))
        _run_cancellable([uv, 'venv', '--quiet', '--allow-existing', '--python', py_version, venv], log, cancel_event)
        py = manage.venv_python(spec.name) or os.path.join(venv, 'bin', 'python')
        at = [lo + span * 0.375]

        def bump(_line):  # pip names no total: a little further with every line it prints, short of the end
            at[0] = min(hi - 1, at[0] + span * 0.015)
            return at[0]

        _run_cancellable(
            [uv, 'pip', 'install', '--python', py, '-e', manage.engine_source(), *spec.runtime.get('packages', [])],
            log,
            cancel_event,
            step_progress=at[0],
            on_line=bump,
        )
    except BaseException:
        if made_engine:
            shutil.rmtree(target, ignore_errors=True)
        elif not had_venv:
            shutil.rmtree(venv, ignore_errors=True)
        manage._forget()
        raise
    manage._forget()
    log(f'{spec.title}: environment installed.', progress=hi)
    return specs.read(target)


def install_engine_task(name, log, cancel_event=None):
    """Install a catalog local engine into ~/.tts-takes/engines/<name>/venv with streamed logs."""
    folder, _ = manage._source(name)
    spec = specs.read(folder)
    if spec.runtime.get('kind', 'python') != 'python':
        raise SystemExit(f'{name} does not require a separate Python environment')
    target = manage.engine_dir(spec.name)
    if os.path.exists(os.path.join(target, 'engine.toml')):
        raise SystemExit(f'{spec.name} is already installed')
    _install_environment(folder, log, cancel_event, 0, 100)
    log(f'{spec.title} installed and ready.', progress=100)
    return {'engine': spec.name, 'target': target}


def parse_size(text):
    """Bytes in a size as descriptions write it ("about 1.3 GB", "~353 MB", "5 KB"; decimal units), or None."""
    m = re.search(r'(\d+(?:\.\d+)?)\s*([KMGT]?)i?B\b', str(text or ''), re.I)
    if not m:
        return None
    return int(float(m.group(1)) * {'': 1, 'K': 1e3, 'M': 1e6, 'G': 1e9, 'T': 1e12}[m.group(2).upper()])


def hf_allow_patterns(spec):
    """Which files of a Hugging Face model to download: the description's `allow_patterns`; with a pinned revision,
    exactly the files it lists; otherwise None (the whole snapshot)."""
    m = spec.models
    if m.get('allow_patterns'):
        return list(m['allow_patterns'])
    if m.get('revision') and m.get('files') and not m.get('full_snapshot'):
        return list(m['files'])
    return None


# run in the engine's own environment (huggingface_hub comes with its packages); arguments as JSON, never as code
HF_DOWNLOAD_SCRIPT = """
import json, sys
from huggingface_hub import snapshot_download
a = json.loads(sys.argv[1])
path = snapshot_download(repo_id=a['repo'], revision=a['revision'], local_dir=a['dest'], allow_patterns=a['allow'])
print('downloaded into ' + str(path))
"""


def _clean_hf_partial(dest):
    """Remove what a stopped snapshot_download leaves in its folder: unfinished files (and their locks) under
    .cache/huggingface, then whichever of those folders are empty."""
    base = os.path.join(dest, '.cache', 'huggingface')
    for root, _dirs, files in os.walk(base, topdown=False):
        for f in files:
            if f.endswith(('.incomplete', '.lock')):
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(root, f))
        with contextlib.suppress(OSError):
            os.rmdir(root)  # only if empty
    with contextlib.suppress(OSError):
        os.rmdir(os.path.join(dest, '.cache'))


def _download_plain(spec, log, cancel_event=None, lo=0.0, hi=100.0, options=None):
    """Download an engine's missing plain model files (checked against their SHA-256) into its download folder,
    logging '<file>: 12.0 / 63.0 MB' about every 2%. Returns (number downloaded, folder)."""
    need = models.missing(spec, options)
    if not need:
        d = spec.model_dir(options)
        log(f'All model files are already downloaded ({d}).', progress=hi)
        return 0, d
    d = spec.download_dir(options)
    os.makedirs(d, exist_ok=True)
    span = (hi - lo) / len(need)
    for idx, f in enumerate(need):
        _check_cancel(cancel_event)
        base = lo + idx * span
        log(f'Downloading {f["file"]} ({f.get("size", "?")})...', progress=base)
        state = {'pct': -2, 'bytes': 0}

        def report(done, total, f=f, base=base, state=state):
            if total:
                pct = 100 * done // total
                if pct >= state['pct'] + 2 or (done == total and pct != state['pct']):
                    state['pct'] = pct
                    log(f'{f["file"]}: {done / 1e6:.1f} / {total / 1e6:.1f} MB', progress=base + span * done / total)
            elif done >= state['bytes'] + 8_000_000:  # no size given: every 8 MB
                state['bytes'] = done
                log(f'{f["file"]}: {done / 1e6:.1f} MB')

        models.download_file(
            models._url(spec, f), os.path.join(d, f['file']), f.get('sha256'), on_progress=report, cancel_event=cancel_event
        )
    log(f'{spec.title} model files verified and ready.', progress=hi)
    return len(need), d


def _download_hf(spec, log, cancel_event=None, lo=0.0, hi=100.0, options=None):
    """Download an engine's Hugging Face model into the central store (or the folder the user named) with
    snapshot_download, run in the engine's own environment, reporting the folder's size every second. Nothing is
    downloaded if it is complete anywhere already (an earlier download in the Hugging Face cache is reused). Cancelled,
    the unfinished files are removed. Returns (repo or 0 if nothing was downloaded, folder)."""
    repo = spec.models['hf_repo']
    where = hf_ready_dir(spec, options)
    if where:
        log(f'{repo} is already downloaded ({where}).', progress=hi)
        return 0, where
    dest = spec.explicit_model_dir(options) or spec.hf_local_dir()
    py = engine_python(None, spec.name)
    expected = parse_size(spec.models.get('size'))
    made_dest = not os.path.exists(dest)
    os.makedirs(dest, exist_ok=True)
    log(f'Downloading {repo} ({spec.models.get("size") or "size unknown"}) into {dest}', progress=lo)
    state = {'t': 0.0, 'mb': -1}

    def tick():
        now = time.monotonic()
        if now - state['t'] < 1.0:
            return
        state['t'] = now
        n = dir_bytes(dest, fresh=True)
        if int(n / 1e6) == state['mb']:
            return
        state['mb'] = int(n / 1e6)
        if expected:
            progress = min(hi - 1, lo + (hi - 1 - lo) * n / expected)
            log(f'Downloading {repo}: {n / 1e6:.0f} / ~{expected / 1e6:.0f} MB', progress=progress)
        else:
            log(f'Downloading {repo}: {n / 1e6:.0f} MB')

    args = {'repo': repo, 'revision': spec.models.get('revision') or None, 'dest': dest, 'allow': hf_allow_patterns(spec)}
    env = {
        **engine_client.local_env(),
        'HF_HUB_DISABLE_PROGRESS_BARS': '1',
        'PYTHONUNBUFFERED': '1',
    }  # our own progress, not tqdm's
    try:
        _run_cancellable(
            [py, '-c', HF_DOWNLOAD_SCRIPT, json.dumps(args)],
            log,
            cancel_event,
            tick=tick,
            env=env,
            shown=[py, '-c', f'"snapshot_download({repo})"'],
        )
    except BaseException as e:
        if isinstance(e, JobCancelled) or (cancel_event is not None and cancel_event.is_set()):
            _clean_hf_partial(dest)
        if made_dest:  # nothing kept: leave no empty folders behind
            with contextlib.suppress(OSError):
                os.rmdir(dest)
            if os.path.dirname(dest) == spec.central_model_dir():
                with contextlib.suppress(OSError):
                    os.rmdir(os.path.dirname(dest))
        raise
    missing = [f for f in spec.models.get('files') or [] if not os.path.exists(os.path.join(dest, f))]
    if missing:
        raise SystemExit(f'{repo}: downloaded, but {", ".join(missing)} is not in {dest}')
    if spec.models.get('sha256'):
        from tts_takes_engine.integrity import verify_snapshot

        verify_snapshot(dest, spec.models)
    log(f'{repo} downloaded ({dir_bytes(dest, fresh=True) / 1e6:.0f} MB).', progress=hi)
    return repo, dest


def fetch_weights(spec, log, cancel_event=None, lo=0.0, hi=100.0, options=None):
    """Download whatever model files an engine still needs (plain files or a Hugging Face model), progress from `lo`
    to `hi`. Returns (number of files / repo downloaded, or 0; the folder they are in, or None)."""
    if spec.model_files():
        return _download_plain(spec, log, cancel_event, lo, hi, options)
    if spec.models.get('hf_repo'):
        return _download_hf(spec, log, cancel_event, lo, hi, options)
    log(f'{spec.title} needs no model download.', progress=hi)
    return 0, None


def setup_engine_task(name, log, cancel_event=None):
    """Download & Install in one cancellable job: the engine's environment if it has none (progress 0-40), then its
    model files into the central store unless they are already somewhere (40-100). Returns {engine, installed (made the
    environment now), downloaded (files or repo; 0 if nothing), weights_path}."""
    spec = specs.find(name)
    if spec.provider_type == 'cloud' or spec.runtime.get('kind') == 'builtin':
        raise SystemExit(f'{spec.title} needs no download and no environment of its own')
    made_env = False
    try:
        engine_python(None, name)
        log(f'{spec.title}: environment already installed.', progress=40)
    except SystemExit:
        toml = specs.installed_toml(name)
        source = os.path.dirname(toml) if os.path.exists(toml) else manage._source(name)[0]
        _install_environment(source, log, cancel_event, 0, 40)
        made_env = True
    _check_cancel(cancel_event)
    manage._forget()
    spec = specs.find(name)  # the installed copy of the description
    downloaded, where = fetch_weights(spec, log, cancel_event, 40, 100)
    manage._forget()
    invalidate_hub_cache()
    log(f'{spec.title} is ready.', progress=100)
    return {'engine': name, 'installed': made_env, 'downloaded': downloaded, 'weights_path': where}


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


def download_models_task(name, log, cancel_event=None):
    """Download missing model weights after explicit UI confirmation, streaming progress: plain files into the engine's
    download folder, a Hugging Face model into the central store (as Download & Install does). Returns {engine,
    downloaded (files or repo; 0 if nothing), weights_path}."""
    spec = specs.find(name)
    if not spec.model_files() and not spec.models.get('hf_repo'):
        log('No separate model download required.', progress=100)
        return {'engine': name, 'downloaded': 0, 'weights_path': None}
    downloaded, where = fetch_weights(spec, log, cancel_event, 0, 100)
    return {'engine': name, 'downloaded': downloaded, 'weights_path': where}


# --- freeing space ----------------------------------------------------------------------------------------------------


def _tts_takes_cache_root():
    """~/.cache/tts-takes (or $XDG_CACHE_HOME/tts-takes): where versions before the central store downloaded to."""
    return os.path.join(os.path.expanduser(os.environ.get('XDG_CACHE_HOME') or os.path.join('~', '.cache')), 'tts-takes')


def _strictly_inside(path, root):
    """Whether `path` (links resolved) is somewhere below `root`, and not `root` itself."""
    p, r = os.path.realpath(path), os.path.realpath(root)
    try:
        return p != r and os.path.commonpath([p, r]) == r
    except ValueError:
        return False


def _overlaps(a, b):
    """Whether one of two folders is, or holds, the other (links resolved)."""
    ra, rb = os.path.realpath(a), os.path.realpath(b)
    try:
        return os.path.commonpath([ra, rb]) in (ra, rb)
    except ValueError:
        return False


def delete_engine_weights(name, include_legacy_hf=False, spec=None):
    """Delete an engine's downloaded model files, after stopping its process: its folder in the central store, and its
    legacy download folder (~/.cache/tts-takes/<engine>). A folder the user named is never deleted, nor (unless
    `include_legacy_hf`) the model's folder in the Hugging Face cache, which other programs share. Every folder deleted
    is checked to be inside the store or one of those caches, never one of them itself.

    Returns {freed_bytes, removed: [path], kept: [{path, reason}]}."""
    spec = spec or specs.find(name)
    if not _local_python(spec):
        raise SystemExit(f'{spec.title} keeps no model files on this machine')
    engine_client.stop(spec.name)
    removed, kept, freed = [], [], [0]
    custom = [d for d in (spec.explicit_model_dir(), spec.described_model_dir()) if d]
    for d in custom:
        if os.path.exists(d):
            where = f'`model_dir` or ${spec.models["dir_env"]}' if spec.models.get('dir_env') else '`model_dir`'
            kept.append({'path': d, 'reason': f'a folder you chose for this engine ({where}); delete it yourself'})

    def remove(path):
        before = dir_bytes(path, fresh=True)
        try:
            shutil.rmtree(path)
        except OSError as e:
            freed[0] += max(0, before - dir_bytes(path, fresh=True))
            kept.append({'path': path, 'reason': f'could not delete all of it: {e}'})
        else:
            freed[0] += before
            removed.append(path)

    central = spec.central_model_dir()
    if os.path.lexists(central):
        if not _strictly_inside(central, specs.models_root()):
            kept.append({'path': central, 'reason': 'it leads outside the model store (a link?)'})
        elif any(_overlaps(central, c) for c in custom):
            kept.append({'path': central, 'reason': 'it is, or holds, a folder you chose for this engine'})
        else:
            remove(central)

    legacy = spec.legacy_model_dir()
    if legacy and os.path.lexists(legacy):
        if os.path.basename(os.path.normpath(legacy)) != spec.name or not _strictly_inside(legacy, _tts_takes_cache_root()):
            kept.append({'path': legacy, 'reason': f'not a tts-takes download folder ({_tts_takes_cache_root()}/<engine>)'})
        elif any(_overlaps(legacy, c) for c in custom):
            kept.append({'path': legacy, 'reason': 'it is, or holds, a folder you chose for this engine'})
        else:
            remove(legacy)

    repo = spec.models.get('hf_repo')
    if repo:
        cached = hf_repo_cache_dir(repo)
        if os.path.lexists(cached):
            in_hub = os.path.dirname(os.path.realpath(cached)) == os.path.realpath(hf_hub_dir())
            if not include_legacy_hf:
                kept.append({'path': cached, 'reason': 'shared Hugging Face cache; pass include_legacy_hf=true to delete'})
            elif not in_hub or not os.path.basename(cached).startswith('models--'):
                kept.append({'path': cached, 'reason': 'not a model folder in the Hugging Face cache'})
            else:
                remove(cached)

    invalidate_hub_cache()
    return {'freed_bytes': freed[0], 'removed': removed, 'kept': kept}


def _installed(project, name):
    try:
        engine_python(project, name)
        return True
    except SystemExit:
        return False


def storage_summary():
    """What the local engines take on disk: {models_root, engines_root, total_weights_bytes, total_venv_bytes, items:
    [{name, title, installed, weights_bytes, venv_bytes, venv_path, weights_path, weights_location}]}. Sizes are reused
    for DU_TTL seconds (see dir_bytes)."""
    items = []
    for name in specs.known():
        try:
            s = specs.find(name)
        except SystemExit:
            continue
        if s.provider_type != 'local' or s.runtime.get('kind', 'python') != 'python':
            continue
        du = engine_disk_usage(s)
        items.append(
            {
                'name': s.name,
                'title': s.title,
                'installed': _installed(None, name),
                'weights_bytes': du['weights_bytes'],
                'venv_bytes': du['venv_bytes'],
                'venv_path': du['venv_path'],
                'weights_path': du['weights_path'],
                'weights_location': du['weights_location'],
            }
        )
    return {
        'models_root': specs.models_root(),
        'engines_root': os.path.join(specs.home(), 'engines'),
        'total_weights_bytes': sum(i['weights_bytes'] for i in items),
        'total_venv_bytes': sum(i['venv_bytes'] for i in items),
        'items': items,
    }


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
