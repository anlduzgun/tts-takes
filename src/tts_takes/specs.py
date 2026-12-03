"""Engine descriptions: what an engine can do and which settings it takes, without importing its code.

An engine's code (its adapter) runs in the engine's own Python environment, which may have packages this one cannot
import. Everything the main process needs to know about an engine (its settings with defaults, how the page and Claude
may change them, what it can do, where its model files are) is in a TOML description instead:

1. `$TTS_TAKES_HOME/engines/<name>/engine.toml` (default home `~/.tts-takes`), for engines added by the user;
2. `catalog/<name>.toml` shipped with tts-takes (Kokoro and Chatterbox);
3. an engine named in a config as "package.module:Class" with no description: its class is imported and read, as before.

See catalog/kokoro.toml for the fields.
"""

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

    def __init__(self, data, source):
        self.data, self.source = data, source
        self.name = data['name']
        self.title = data.get('title', self.name)
        self.adapter = data.get('adapter', '')
        self.about = ' '.join(data.get('about', '').split())
        self.languages = list(data.get('languages', []))
        caps = data.get('capabilities', {})
        self.deterministic = not caps.get('seed', True)
        self.timed = bool(caps.get('timings', False))
        self.phonemes = bool(caps.get('phonemes', False))
        self.voices = caps.get('voices', 'none')
        self.reference_from = bool(caps.get('reference_from', False))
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
    installed = os.path.join(home(), 'engines', name, 'engine.toml')
    if '/' not in name and ':' not in name and os.path.exists(installed):
        with open(installed, 'rb') as f:
            spec = EngineSpec(tomllib.load(f), installed)
    elif '/' not in name and ':' not in name and _catalog().joinpath(f'{name}.toml').is_file():
        spec = EngineSpec(tomllib.loads(_catalog().joinpath(f'{name}.toml').read_text(encoding='utf-8')), f'catalog/{name}.toml')
    elif ':' in name:
        from .engines import load_class

        spec = EngineSpec.from_class(name, load_class(name))
    else:
        raise SystemExit(f'unknown engine "{name}"; known: {", ".join(known())} (or give "package.module:Class")')
    if spec.name != name and ':' not in name:
        raise SystemExit(f'{spec.source}: describes "{spec.name}", expected "{name}"')
    _cache[key] = spec
    return spec


def known():
    """Names of the engines that have a description: the catalog's, then the ones added under the home folder."""
    names = [p.name[: -len('.toml')] for p in _catalog().iterdir() if p.name.endswith('.toml')]
    d = os.path.join(home(), 'engines')
    if os.path.isdir(d):
        names += [n for n in os.listdir(d) if os.path.exists(os.path.join(d, n, 'engine.toml'))]
    return sorted(set(names), key=lambda n: (CATALOG_ORDER.index(n) if n in CATALOG_ORDER else len(CATALOG_ORDER), n))


#: the order the shipped engines are listed in (on the page, in `doctor`); engines the user adds follow, by name
CATALOG_ORDER = ('kokoro', 'chatterbox')
