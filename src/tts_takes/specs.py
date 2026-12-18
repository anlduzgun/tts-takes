"""Engine descriptions: what an engine can do and which settings it takes, without importing its code.

An engine's code (its adapter) runs in the engine's own Python environment, which may have packages this one cannot
import. Everything the main process needs to know about an engine (its settings with defaults, how the page and Claude
may change them, what it can do, where its model files are) is in a TOML description instead:

1. `$TTS_TAKES_HOME/engines/<name>/engine.toml` (default home `~/.tts-takes`): engines added with `tts-takes engine add`;
2. `catalog/<name>/engine.toml` shipped with tts-takes (recipes only, no weights), which `engine add` copies from;
3. an engine named in a config as "package.module:Class" with no description: its class is imported and read, as before.

An engine is a folder: engine.toml and the adapter it names ("adapter:KokoroEngine" is adapter.py in that folder, which
the engine process puts first on its import path). See catalog/kokoro/engine.toml for the fields.
"""

import hashlib
import json
import os
import platform
import re
import sys
from importlib import resources
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib


def home():
    """Where tts-takes keeps the engines the user adds (their descriptions and environments)."""
    return os.path.expanduser(os.environ.get('TTS_TAKES_HOME') or os.path.join('~', '.tts-takes'))


def _models_dir_preference():
    try:
        from .secrets import load_preferences  # imported here: secrets imports this module

        d = load_preferences().get('models_dir')
    except Exception:
        return None
    return d.strip() if isinstance(d, str) and d.strip() else None


def models_root():
    """The central model store, one folder per engine (`<root>/<engine>/`): $TTS_TAKES_MODELS_DIR, then the
    `models_dir` preference (Settings → Model Storage), then `<home>/models` (default ~/.tts-takes/models).
    Engine processes are given it as TTS_TAKES_MODELS_DIR, so they look where the page downloads to."""
    d = os.environ.get('TTS_TAKES_MODELS_DIR') or _models_dir_preference()
    return os.path.abspath(os.path.expanduser(d)) if d else os.path.join(home(), 'models')


def custom_models_root():
    """Whether the user chose a models folder (environment or preference) instead of the default one."""
    return bool(os.environ.get('TTS_TAKES_MODELS_DIR') or _models_dir_preference())


def _catalog():
    return resources.files('tts_takes').joinpath('catalog')


def is_apple_silicon():
    """Whether this host is an Apple Silicon Mac (where MLX runs natively)."""
    return sys.platform == 'darwin' and platform.machine().lower() in ('arm64', 'aarch64')


def platform_keys():
    """Matching `[platforms.<key>]` override sections in an engine.toml, in merge order."""
    keys = []
    if sys.platform.startswith('linux'):
        keys.append('linux')
    elif sys.platform == 'darwin':
        keys.append('darwin')
        keys.append('apple_silicon' if is_apple_silicon() else 'intel_mac')
    elif sys.platform == 'win32':
        keys.append('windows')
    return tuple(keys)


def _deep_merge(base, override):
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _apply_platform(data):
    """Apply matching `[platforms.<key>]` overrides from an engine.toml (without mutating the raw dict)."""
    platforms = data.get('platforms')
    if not isinstance(platforms, dict):
        return data
    merged = {k: v for k, v in data.items() if k != 'platforms'}
    for key in platform_keys():
        patch = platforms.get(key)
        if isinstance(patch, dict):
            merged = _deep_merge(merged, patch)
    return merged


class EngineSpec:
    """One engine's description. `defaults`, `controls`, `deterministic`, `timed` and `phonemes` mean what the
    attributes of the same names (`settings` for `defaults`) mean on an engine class (see engines/__init__.py)."""

    def __init__(self, data, source, folder=None):
        self.data, self.source, self.folder = data, source, folder
        self.name = data['name']
        self.title = data.get('title', self.name)
        self.adapter = data.get('adapter', '')
        self.about = ' '.join(data.get('about', '').split())
        self.languages = list(data.get('languages', []))
        self.license = data.get('license', '')
        self.provider_type = data.get('provider_type', 'local')
        self.specs = dict(data.get('specs', {}))
        self.auth = dict(data.get('auth', {}))
        caps = data.get('capabilities', {})
        self.deterministic = not caps.get('seed', True)
        self.timed = bool(caps.get('timings', False))
        self.phonemes = bool(caps.get('phonemes', False))
        self.voices = caps.get('voices', 'none')
        self.reference_from = bool(caps.get('reference_from', False))
        self.style_prompt = bool(caps.get('style_prompt', False))
        self.runtime = data.get('runtime', {})
        self.models = data.get('models', {})
        self.defaults, self.controls = {}, {}
        for key, s in data.get('settings', {}).items():
            self.defaults[key] = s.get('default')  # TOML has no null: a setting without a default is empty
            c = {k: v for k, v in s.items() if k != 'default'}
            if 'options' in c:
                c['options'] = [None if o == '' else o for o in c['options']]
            if c.get('kind'):
                self.controls[key] = c
        order = data.get('ui', {}).get('order')
        if order:
            self.controls = {k: self.controls[k] for k in order if k in self.controls} | {
                k: v for k, v in self.controls.items() if k not in order
            }

    @classmethod
    def from_class(cls, name, engine_cls):
        """A description read from an engine class (for engines named as "package.module:Class" without one)."""
        settings = {k: {'default': v, **engine_cls.controls.get(k, {})} for k, v in engine_cls.settings.items()}
        data = {
            'name': name,
            'adapter': name,
            'about': (engine_cls.__doc__ or '').strip(),
            'capabilities': {
                'seed': not engine_cls.deterministic,
                'timings': engine_cls.timed,
                'phonemes': engine_cls.phonemes,
            },
            'settings': settings,
        }
        spec = cls(data, f'class {name}')
        # keep the class's own values (an option list may legitimately contain None, which TOML could not)
        spec.defaults, spec.controls = dict(engine_cls.settings), dict(engine_cls.controls)
        return spec

    def explicit_model_dir(self, options=None):
        """A folder the user named for this engine's model files: the config's `model_dir`, then the environment
        variable the description names. None if neither is set."""
        options = options or {}
        d = options.get('model_dir') or (os.environ.get(self.models['dir_env']) if self.models.get('dir_env') else None)
        return os.path.expanduser(d) if d else None

    def central_model_dir(self):
        """This engine's folder in the central model store (`models_root()/<name>`), where new downloads go."""
        return os.path.join(models_root(), self.name)

    def legacy_model_dir(self):
        """The description's default folder when it is a cache folder (`~/.cache/...`, e.g. ~/.cache/tts-takes/kokoro,
        where versions before the central store downloaded to), or None. Followed for reading, never downloaded to."""
        d = self.models.get('default_dir')
        if not d or not d.startswith('~/.cache/'):
            return None
        if os.environ.get('XDG_CACHE_HOME'):  # where Linux users keep caches
            d = os.path.join(os.environ['XDG_CACHE_HOME'], d[len('~/.cache/') :])
        return os.path.expanduser(d)

    def described_model_dir(self):
        """A default folder the description insists on (neither a cache folder nor the central store's own
        `~/.tts-takes/models/<name>`): engines added from elsewhere that keep their files in a place of their own."""
        d = self.models.get('default_dir')
        if not d or d.startswith(('~/.cache/', '~/.tts-takes/models/')):
            return None
        return os.path.expanduser(d)

    def weights_in(self, folder):
        """Whether `folder` holds every plain model file the description lists."""
        files = self.model_files()
        return bool(folder and files and all(os.path.exists(os.path.join(folder, f['file'])) for f in files))

    def model_dir(self, options=None):
        """The folder with the engine's model files, if it keeps them in one: a folder the user named (config
        `model_dir`, then the description's environment variable); else, for plain downloads, the central store if
        the files are there, then the legacy default folder if they are there (so earlier downloads are reused, never
        fetched again). With neither, the default folder (or the central store, when the user chose a models folder or
        the description names none). None if the engine has no such folder."""
        explicit = self.explicit_model_dir(options) or self.described_model_dir()
        if explicit:
            return explicit
        legacy = self.legacy_model_dir()
        if self.model_files():
            central = self.central_model_dir()
            if self.weights_in(central):
                return central
            if self.weights_in(legacy):
                return legacy
            if not legacy or custom_models_root():
                return central
        return legacy

    def download_dir(self, options=None):
        """Where missing plain model files are downloaded to: a folder the user named (or the description insists
        on), else the central store."""
        return self.explicit_model_dir(options) or self.described_model_dir() or self.central_model_dir()

    def hf_local_dir(self, repo=None):
        """The central-store folder for a Hugging Face model (`<root>/<name>/<owner>--<repo>`), which
        `snapshot_download(..., local_dir=...)` fills; None if the engine has no Hugging Face model."""
        repo = repo or self.models.get('hf_repo')
        return os.path.join(self.central_model_dir(), repo.replace('/', '--')) if repo else None

    def model_files(self):
        """[{file, size, sha256}] for engines that download plain files (empty for Hugging Face models)."""
        return [f if isinstance(f, dict) else {'file': f} for f in self.models.get('files', []) if not self.models.get('hf_repo')]

    def __repr__(self):
        return f'<EngineSpec {self.name} from {self.source}>'


_cache = {}

# Studio and MCP also restrict lookups without a project. The CLI can inspect a class directly.
configured_classes_only = False

# Only substitute shipped, unmodified copies that predate verification. Locally edited adapters stay in charge.
_OLD_ADAPTERS = {
    'chatterbox': {
        '469bdbe596f07754cfbdaadbb708c34406486f8c8c6906c4b43b17216b9a2984',
        '55e59247d329d11cfface2c5e00603267cf7493445b98485f70b60c366ccb37e',
    },
    'qwen3-tts': {'38d4ed2e3bd8d3dae809a7d9981e37d551a7d685d32274a731eedb5fb2d54f34'},
}


def _refresh_model_pins(spec, catalog):
    """Carry catalog integrity fixes into older recipes in memory, preserving local sources and package choices."""
    old, new = spec.models, catalog.models
    if spec.name == 'piper':
        for entry in spec.model_files():
            for pinned in catalog.model_files():
                legacy_url = re.sub(r'/resolve/[0-9a-f]{40}/', '/resolve/main/', pinned['url'])
                if entry['file'] == pinned['file'] and entry.get('url') == legacy_url and not entry.get('sha256'):
                    entry.update(url=pinned['url'], sha256=pinned['sha256'])
        return
    if spec.name not in _OLD_ADAPTERS or old.get('hf_repo') != new.get('hf_repo') or old.get('files') != new.get('files'):
        return
    keys = ('revision', 'sha256', 'revisions', 'full_snapshot')
    if 'allow_patterns' in old or any(key in old and old[key] != new.get(key) for key in keys):
        return
    try:
        code = (Path(spec.folder) / 'adapter.py').read_bytes().replace(b'\r\n', b'\n')
    except OSError:
        return
    if hashlib.sha256(code).hexdigest() in _OLD_ADAPTERS[spec.name]:
        spec.folder = catalog.folder
        for key in keys:
            if key in new:
                old[key] = new[key]


def find(name, project=None):
    """The description of the engine called `name` (or given as "package.module:Class"). Raises SystemExit if unknown."""
    # A cached description is shared. Permission to use the class belongs to this config alone.
    if ':' in name and (project is not None or configured_classes_only):
        if name not in getattr(project, 'engine_classes', ()):
            raise SystemExit(f'unknown engine "{name}": an engine class is used only when a project config names it')
    key = (name, home(), platform_keys())
    if key in _cache:
        return _cache[key]
    spec = None
    plain = '/' not in name and ':' not in name and name not in ('', '.', '..')
    if plain and os.path.exists(installed_toml(name)):
        spec = read(os.path.dirname(installed_toml(name)))
        cat = catalog_folder(name)
        if cat:
            cat_spec = read(cat, f'catalog/{name}')
            if not spec.specs and cat_spec.specs:
                spec.specs = dict(cat_spec.specs)
            # Older installs keep a copy of the recipe. Refresh platform hints without
            # reinstalling the engine, changing its packages or editing the user's file.
            if spec.adapter == cat_spec.adapter and spec.runtime.get('module') == cat_spec.runtime.get('module'):
                _refresh_model_pins(spec, cat_spec)
                if 'speed_note' in cat_spec.specs and 'Apple Silicon' in spec.specs.get('speed_note', ''):
                    spec.specs['speed_note'] = cat_spec.specs['speed_note']
                if cat_spec.runtime.get('requires_apple_silicon'):
                    spec.runtime.setdefault('requires_apple_silicon', True)
            if not spec.auth and cat_spec.auth:
                spec.auth = dict(cat_spec.auth)
            if not spec.license and cat_spec.license:
                spec.license = cat_spec.license
            if 'provider_type' not in spec.data:
                spec.provider_type = cat_spec.provider_type
    elif plain and catalog_folder(name):
        spec = read(catalog_folder(name), f'catalog/{name}')
    elif ':' in name:
        from .engines import load_class

        try:
            spec = EngineSpec.from_class(name, load_class(name))
        except SystemExit:
            raise
        except Exception as e:  # no such module or class, or a class that is no engine
            raise SystemExit(f'engine "{name}" cannot be used: {type(e).__name__}: {e}') from None
    else:
        raise SystemExit(f'unknown engine "{name}"; known: {", ".join(known())} (or give "package.module:Class")')
    if spec.name != name and ':' not in name:
        raise SystemExit(f'{spec.source}: describes "{spec.name}", expected "{name}"')
    _cache[key] = spec
    return spec


def installed_toml(name):
    return os.path.join(home(), 'engines', name, 'engine.toml')


def catalog_folder(name):
    """The folder of a catalog engine (engine.toml + adapter), or None."""
    d = _catalog().joinpath(name)
    return str(d) if d.joinpath('engine.toml').is_file() else None


def read(folder, source=None):
    """The description in folder/engine.toml (with any matching `[platforms.<key>]` overrides applied)."""
    path = os.path.join(folder, 'engine.toml')
    with open(path, 'rb') as f:
        return EngineSpec(_apply_platform(tomllib.load(f)), source or path, folder)


def known():
    """Names of the engines that have a description: the catalog's, then the ones added under the home folder."""
    names = [p.name for p in _catalog().iterdir() if p.joinpath('engine.toml').is_file()]
    d = os.path.join(home(), 'engines')
    if os.path.isdir(d):
        names += [n for n in os.listdir(d) if os.path.exists(os.path.join(d, n, 'engine.toml'))]
    return sorted(set(names), key=lambda n: (CATALOG_ORDER.index(n) if n in CATALOG_ORDER else len(CATALOG_ORDER), n))


#: the order the shipped engines are listed in (on the page, in `doctor`); engines the user adds follow, by name
CATALOG_ORDER = ('kokoro', 'chatterbox', 'piper', 'qwen3-tts', 'gemini-tts')


def registry_previews():
    """Curated comparison entries for additional open-source and cloud engines shown in the Model Hub."""
    p = _catalog().joinpath('registry.json')
    if not p.is_file():
        return []
    return json.loads(p.read_text(encoding='utf-8'))
