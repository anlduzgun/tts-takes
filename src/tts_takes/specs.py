"""Engine descriptions: what an engine can do and which settings it takes, without importing its code.

An engine's code (its adapter) runs in the engine's own Python environment, which may have packages this one cannot
import. Everything the main process needs to know about an engine (its settings with defaults, how the page and Claude
may change them, what it can do, where its model files are) is in a TOML description instead:

1. `$TTS_TAKES_HOME/engines/<name>/engine.toml` (default home `~/.tts-takes`): engines added with `tts-takes engine add`;
2. `catalog/<name>/engine.toml` shipped with tts-takes (Kokoro and Chatterbox), which `engine add` copies from;
3. an engine named in a config as "package.module:Class" with no description: its class is imported and read, as before.

An engine is a folder: engine.toml and the adapter it names ("adapter:KokoroEngine" is adapter.py in that folder, which
the engine process puts first on its import path). See catalog/kokoro/engine.toml for the fields.
"""

import json
import os
import sys
from importlib import resources

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib


def home():
    """Where tts-takes keeps the engines the user adds (their descriptions and environments)."""
    return os.path.expanduser(os.environ.get('TTS_TAKES_HOME') or os.path.join('~', '.tts-takes'))


def _catalog():
    return resources.files('tts_takes').joinpath('catalog')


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

    def model_dir(self, options=None):
        """The folder with the engine's model files, if it keeps them in one: the config's `model_dir`, then the
        environment variable the description names, then its default folder. None if it has no such folder."""
        options = options or {}
        d = options.get('model_dir') or (os.environ.get(self.models['dir_env']) if self.models.get('dir_env') else None)
        d = d or self.models.get('default_dir')
        if d and d.startswith('~/.cache/') and os.environ.get('XDG_CACHE_HOME'):  # where Linux users keep caches
            d = os.path.join(os.environ['XDG_CACHE_HOME'], d[len('~/.cache/') :])
        return os.path.expanduser(d) if d else None

    def model_files(self):
        """[{file, size, sha256}] for engines that download plain files (empty for Hugging Face models)."""
        return [f if isinstance(f, dict) else {'file': f} for f in self.models.get('files', []) if not self.models.get('hf_repo')]

    def __repr__(self):
        return f'<EngineSpec {self.name} from {self.source}>'


_cache = {}


def find(name):
    """The description of the engine called `name` (or given as "package.module:Class"). Raises SystemExit if unknown."""
    key = (name, home())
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

        spec = EngineSpec.from_class(name, load_class(name))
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
    """The description in folder/engine.toml."""
    path = os.path.join(folder, 'engine.toml')
    with open(path, 'rb') as f:
        return EngineSpec(tomllib.load(f), source or path, folder)


def known():
    """Names of the engines that have a description: the catalog's, then the ones added under the home folder."""
    names = [p.name for p in _catalog().iterdir() if p.joinpath('engine.toml').is_file()]
    d = os.path.join(home(), 'engines')
    if os.path.isdir(d):
        names += [n for n in os.listdir(d) if os.path.exists(os.path.join(d, n, 'engine.toml'))]
    return sorted(set(names), key=lambda n: (CATALOG_ORDER.index(n) if n in CATALOG_ORDER else len(CATALOG_ORDER), n))


#: the order the shipped engines are listed in (on the page, in `doctor`); engines the user adds follow, by name
CATALOG_ORDER = ('kokoro', 'chatterbox', 'gemini-tts')


def registry_previews():
    """Curated comparison entries for additional open-source and cloud engines shown in the Model Hub."""
    p = _catalog().joinpath('registry.json')
    if not p.is_file():
        return []
    return json.loads(p.read_text(encoding='utf-8'))
