"""Qwen3-TTS (Alibaba, Apache 2.0) across both Apple Silicon (mlx-audio) and Linux / PyTorch (qwen-tts).

CustomVoice models speak as one of nine built-in speakers and follow a natural-language style prompt (`instruct`); the
VoiceDesign model makes a new voice from that prompt instead. Models come whole from Hugging Face into the central model
store, `<models_root>/qwen3-tts/<owner>--<repo>` (where Model Hub downloads them); one model is kept in memory at a time.

The host process reads this module's constants (VOICES, VOICE_META) by loading it by path, so the top level imports only
the standard library, numpy and tts_takes_engine; mlx/mlx-audio or torch/qwen_tts are imported in the engine process.
"""

import contextlib
import gc
import importlib
import inspect
import os
import platform
import sys

import numpy as np
from tts_takes_engine import Engine, ask, fetch, log

DEFAULT_MLX_REPO = 'mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-4bit'
DEFAULT_TORCH_REPO = 'Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice'

#: the built-in speakers of the CustomVoice models
VOICES = ['Vivian', 'Serena', 'Ryan', 'Aiden', 'Ono Anna', 'Elias', 'Eldric Sage', 'Momo', 'Bunny']

#: native language and voice of each speaker, for the page's voice menu (every speaker can read every language)
VOICE_META = {
    'Vivian': 'Chinese · Female',
    'Serena': 'Chinese · Female',
    'Ryan': 'English · Male',
    'Aiden': 'English · Male',
    'Ono Anna': 'Japanese · Female',
    'Elias': 'English · Male',
    'Eldric Sage': 'English · Male',
    'Momo': 'Chinese · Female',
    'Bunny': 'Chinese · Female',
}


def models_root():
    """The central model store. tts-takes always gives engine processes TTS_TAKES_MODELS_DIR; without it (an adapter
    run by hand), the default `<TTS_TAKES_HOME or ~/.tts-takes>/models`."""
    d = os.environ.get('TTS_TAKES_MODELS_DIR')
    if d:
        return os.path.abspath(os.path.expanduser(d))
    return os.path.join(os.path.expanduser(os.environ.get('TTS_TAKES_HOME') or '~/.tts-takes'), 'models')


def _kwargs_for(fn, kwargs):
    """The keyword arguments `fn` accepts: all of them if it takes **kwargs or its signature cannot be read."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return dict(kwargs)
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return dict(kwargs)
    return {k: v for k, v in kwargs.items() if k in params}


def _mlx_loader():
    """mlx-audio's model loader (`mlx_audio.tts.utils.load_model`; `load` in versions that name it so)."""
    errors = []
    for mod_name, names in (('mlx_audio.tts.utils', ('load_model', 'load')), ('mlx_audio.tts', ('load_model', 'load'))):
        try:
            mod = importlib.import_module(mod_name)
        except ImportError as e:
            errors.append(f'{mod_name}: {e}')
            continue
        for n in names:
            fn = getattr(mod, n, None)
            if callable(fn):
                return fn
    raise SystemExit(
        "mlx-audio is not installed in this engine's environment, or has no model loader"
        + (f' ({"; ".join(errors)})' if errors else '')
        + '. Install it in Model Hub → Download & Install, or with `tts-takes engine update qwen3-tts`.'
    )


def _qwen_tts_model_cls():
    """Official qwen-tts PyTorch model class (`qwen_tts.Qwen3TTSModel`)."""
    try:
        mod = importlib.import_module('qwen_tts')
    except ImportError as e:
        raise SystemExit(
            f"qwen-tts is not installed in this engine's environment ({e}). "
            'Install it in Model Hub → Download & Install, or with `tts-takes engine update qwen3-tts`.'
        ) from None
    cls = getattr(mod, 'Qwen3TTSModel', None)
    if cls is None or not callable(getattr(cls, 'from_pretrained', None)):
        raise SystemExit(
            'qwen_tts.Qwen3TTSModel.from_pretrained was not found; upgrade with `tts-takes engine update qwen3-tts`.'
        )
    return cls


def _norm_speaker(name):
    return ''.join(ch for ch in str(name or '').lower() if ch.isalnum())


class Qwen3TTSEngine(Engine):
    name = 'qwen3-tts'  # settings, controls, capabilities and model files: engine.toml next to this file

    model = None
    repo = None
    path = None
    mx = None
    torch = None
    device = None

    def list_voices(self):
        return list(VOICES)

    def _backend(self):
        """'mlx' on Apple Silicon / mlx_audio recipes, 'torch' on Linux / qwen_tts recipes."""
        module = ((self.spec or {}).get('runtime') or {}).get('module')
        if module == 'qwen_tts':
            return 'torch'
        if module == 'mlx_audio':
            return 'mlx'
        return 'mlx' if (sys.platform == 'darwin' and platform.machine().lower() in ('arm64', 'aarch64')) else 'torch'

    def _models(self):
        return (self.spec or {}).get('models') or {}

    def _default_repo(self):
        setting = ((self.spec or {}).get('settings') or {}).get('model') or {}
        fallback = DEFAULT_MLX_REPO if self._backend() == 'mlx' else DEFAULT_TORCH_REPO
        return setting.get('default') or self._models().get('hf_repo') or fallback

    def _named_dir(self):
        """A folder the user named (config `model_dir`, then $TTS_TAKES_QWEN3_TTS_DIR), or None."""
        d = self.options.get('model_dir') or os.environ.get(self._models().get('dir_env') or 'TTS_TAKES_QWEN3_TTS_DIR')
        return os.path.expanduser(d) if d else None

    def local_dir(self, repo):
        """Where `repo` is (or goes): a folder the user named, which holds one model and is used as it is; else
        `<models_root>/qwen3-tts/<owner>--<repo>`."""
        return self._named_dir() or os.path.join(models_root(), self.name, repo.replace('/', '--'))

    def _hf_cached(self, repo, revision):
        """The snapshot folder of an earlier download of `repo` in the Hugging Face cache (by mlx-audio, qwen-tts or
        another program), reused as it is, as Model Hub counts it as downloaded; None if there is none."""
        try:
            from huggingface_hub import try_to_load_from_cache

            path = try_to_load_from_cache(repo, 'config.json', revision=revision)
        except Exception:  # no huggingface_hub, or one without that function
            return None
        return os.path.dirname(path) if isinstance(path, str) else None

    def _ensure_model(self, repo, interactive=True):
        """The folder with `repo`'s files: the central store's (or the folder the user named), else an earlier download
        in the Hugging Face cache; downloaded into the former (after asking) if it is in neither."""
        d = self.local_dir(repo)
        if os.path.exists(os.path.join(d, 'config.json')):
            return d
        m = self._models()
        revision = m.get('revision') if repo == m.get('hf_repo') else m.get('revisions', {}).get(repo)
        if not revision:
            raise SystemExit(f'No pinned revision for {repo}. Use a trusted local model folder or update the engine recipe.')
        cached = None if self._named_dir() else self._hf_cached(repo, revision)
        if cached:
            return cached
        if not interactive:
            raise SystemExit(
                f'Qwen3-TTS model {repo} is not in {d}; nothing downloaded. '
                'Download it in Model Hub → Download & Install, or answer yes when asked.'
            )
        folder = fetch(repo)  # in an engine process (no internet): tts-takes asks and downloads; run by hand: None
        if folder:
            return folder
        size = f' ({m["size"]})' if m.get('size') and repo == m.get('hf_repo') else ''
        licence = (self.spec or {}).get('license') or 'see the model card'
        question = (
            f'Qwen3-TTS needs the model {repo}{size} from https://huggingface.co/{repo} (licence: {licence}). '
            f'It goes into {d}. Download?'
        )
        if not ask(question):
            raise SystemExit(
                f'Qwen3-TTS model {repo} is not in {d}; nothing downloaded. '
                'Download it in Model Hub → Download & Install, or answer yes when asked.'
            )
        log(f'downloading {repo}{size}; this takes a while')
        from huggingface_hub import snapshot_download

        os.makedirs(d, exist_ok=True)
        snapshot_download(repo_id=repo, revision=revision, local_dir=d)
        return d

    def load(self):
        if self._backend() == 'mlx':
            import mlx.core as mx

            self.mx = mx
        else:
            import torch

            self.torch = torch
            self.device = self._pick_torch_device(torch)
        self._load_model(self._default_repo())

    def _pick_torch_device(self, torch):
        explicit = self.options.get('device')
        if explicit and explicit != 'auto':
            return str(explicit)
        cuda = getattr(torch, 'cuda', None)
        if cuda is not None and callable(getattr(cuda, 'is_available', None)) and cuda.is_available():
            return 'cuda:0'
        return 'cpu'

    def _pick_torch_dtype(self, torch, device):
        if str(device).startswith('cuda'):
            cuda = getattr(torch, 'cuda', None)
            bf16_ok = callable(getattr(cuda, 'is_bf16_supported', None)) and cuda.is_bf16_supported()
            return getattr(torch, 'bfloat16', torch.float16) if bf16_ok else torch.float16
        return torch.float32

    def _load_torch_model(self, path):
        cls = _qwen_tts_model_cls()
        torch = self.torch
        device = self.device or self._pick_torch_device(torch)
        self.device = device
        dtype = self._pick_torch_dtype(torch, device)
        kw = _kwargs_for(
            cls.from_pretrained,
            {'device_map': device, 'dtype': dtype, 'torch_dtype': dtype, 'attn_implementation': 'sdpa'},
        )
        # Prefer `dtype` over deprecated `torch_dtype` if both passed through (**kwargs)
        if 'dtype' in kw and 'torch_dtype' in kw:
            kw.pop('torch_dtype', None)
        try:
            return cls.from_pretrained(path, **kw)
        except (TypeError, ValueError):
            kw.pop('attn_implementation', None)
            return cls.from_pretrained(path, **kw)

    def _load_model(self, repo):
        """Load `repo`, dropping the model loaded before (only one is kept in memory)."""
        path = self._ensure_model(repo)
        if self.model is not None and path == self.path:  # a folder the user named holds the one model there is
            self.repo = repo
            return self.model
        self._drop()
        if self._backend() == 'mlx':
            loader = _mlx_loader()
            log(f'loading {repo}')
            self.model = loader(path)
        else:
            log(f'loading {repo} on {self.device or "cpu"}')
            self.model = self._load_torch_model(path)
        self.repo, self.path = repo, path
        return self.model

    def _drop(self):
        if self.model is not None:
            model = self.model
            self.model = self.repo = self.path = None
            del model
            gc.collect()
            self._clear_cache()

    def _clear_cache(self):
        """Release backend allocator caches (Metal on MLX; CUDA on PyTorch)."""
        if self.mx is not None:
            mx = self.mx
            clear = getattr(mx, 'clear_cache', None)
            if not callable(clear):
                clear = getattr(getattr(mx, 'metal', None), 'clear_cache', None)
            if callable(clear):
                clear()
        if self.torch is not None:
            cuda = getattr(self.torch, 'cuda', None)
            if (
                cuda is not None
                and callable(getattr(cuda, 'is_available', None))
                and cuda.is_available()
                and callable(getattr(cuda, 'empty_cache', None))
            ):
                cuda.empty_cache()

    def _to_numpy(self, audio):
        if hasattr(audio, 'detach') and callable(audio.detach):
            audio = audio.detach()
        if hasattr(audio, 'cpu') and callable(audio.cpu):
            audio = audio.cpu()
        if hasattr(audio, 'float') and callable(audio.float):
            audio = audio.float()
        if hasattr(audio, 'numpy') and callable(audio.numpy):
            return np.asarray(audio.numpy(), dtype=np.float32).reshape(-1)
        try:
            return np.asarray(audio, dtype=np.float32).reshape(-1)
        except (TypeError, ValueError, RuntimeError):  # e.g. a bfloat16 mx.array, which numpy cannot read directly
            return np.asarray(audio.astype(self.mx.float32), dtype=np.float32).reshape(-1)

    def _resolve_speaker(self, model, voice):
        """Match speaker names across minor formatting differences (e.g. 'Ono Anna' vs 'Ono_Anna')."""
        getter = getattr(model, 'get_supported_speakers', None)
        if not callable(getter):
            return voice
        try:
            supported = list(getter() or [])
        except Exception:
            return voice
        if not supported or voice in supported:
            return voice
        want = _norm_speaker(voice)
        for cand in supported:
            if _norm_speaker(cand) == want:
                return cand
        return voice

    def _synth_mlx(self, model, repo, text, voice, lang, instruct, speed, seed):
        if seed is not None:
            self.mx.random.seed(int(seed))
        design = 'VoiceDesign' in repo
        if design and callable(getattr(model, 'generate_voice_design', None)):  # the voice from the description
            fn, kw = model.generate_voice_design, {'text': text, 'language': lang, 'instruct': instruct}
        elif not design and callable(getattr(model, 'generate_custom_voice', None)):
            fn, kw = model.generate_custom_voice, {'text': text, 'speaker': voice, 'language': lang}
            if instruct:
                kw['instruct'] = instruct
        else:  # an mlx-audio without the Qwen3 entry points: its generic generate()
            fn, kw = model.generate, {'text': text, 'voice': voice, 'lang_code': lang}
            if instruct:
                kw['instruct'] = instruct
        kw['speed'] = speed
        results = fn(**_kwargs_for(fn, kw))
        if hasattr(results, 'audio'):  # one result rather than a generator or list of segments
            results = [results]

        parts, sr = [], None
        for res in results or []:
            audio = getattr(res, 'audio', None)
            if audio is None:
                continue
            a = self._to_numpy(audio)
            if a.size:
                parts.append(a)
            sr = sr or getattr(res, 'sample_rate', None)
        results = res = audio = None  # let go of the MLX arrays before the cache is cleared
        x = np.concatenate(parts) if parts else np.zeros(0, np.float32)
        del parts
        sr = sr or getattr(model, 'sample_rate', None) or 24000
        return x, int(sr)

    def _synth_torch(self, model, repo, text, voice, lang, instruct, speed, seed):
        torch = self.torch
        if seed is not None and torch is not None:
            if callable(getattr(torch, 'manual_seed', None)):
                torch.manual_seed(int(seed))
            cuda = getattr(torch, 'cuda', None)
            if (
                cuda is not None
                and callable(getattr(cuda, 'is_available', None))
                and cuda.is_available()
                and callable(getattr(cuda, 'manual_seed_all', None))
            ):
                cuda.manual_seed_all(int(seed))

        design = 'VoiceDesign' in repo
        speaker = self._resolve_speaker(model, voice)
        if design and callable(getattr(model, 'generate_voice_design', None)):
            fn, kw = model.generate_voice_design, {'text': text, 'language': lang, 'instruct': instruct}
        elif not design and callable(getattr(model, 'generate_custom_voice', None)):
            fn, kw = model.generate_custom_voice, {'text': text, 'speaker': speaker, 'language': lang}
            if instruct:
                kw['instruct'] = instruct
        else:
            fn, kw = model.generate, {'text': text, 'speaker': speaker, 'language': lang}
            if instruct:
                kw['instruct'] = instruct
        kw['speed'] = speed

        ctx = (
            torch.inference_mode()
            if (torch is not None and callable(getattr(torch, 'inference_mode', None)))
            else contextlib.nullcontext()
        )
        with ctx:
            out = fn(**_kwargs_for(fn, kw))

        sr = getattr(model, 'sample_rate', None) or 24000
        if isinstance(out, tuple) and len(out) == 2 and isinstance(out[1], (int, float)):
            wavs, sr = out[0], int(out[1])
        else:
            wavs = out

        parts = []
        if isinstance(wavs, (list, tuple)):
            for item in wavs:
                if item is None:
                    continue
                a = self._to_numpy(item)
                if a.size:
                    parts.append(a)
        elif wavs is not None:
            a = self._to_numpy(wavs)
            if a.size:
                parts.append(a)
        out = wavs = None
        x = np.concatenate(parts) if parts else np.zeros(0, np.float32)
        del parts
        return x, int(sr)

    def synth(self, text, settings, seed, phonemes=None):
        repo = settings.get('model') or self.repo or self._default_repo()
        model = self.model if self.model is not None and repo == self.repo else self._load_model(repo)
        voice = settings.get('voice') or 'Ryan'
        lang = settings.get('language') or 'Auto'
        instruct = settings.get('style_prompt') or ''
        speed = float(settings.get('speed') or 1.0)

        if self._backend() == 'mlx':
            x, sr = self._synth_mlx(model, repo, text, voice, lang, instruct, speed, seed)
        else:
            x, sr = self._synth_torch(model, repo, text, voice, lang, instruct, speed, seed)

        gc.collect()
        self._clear_cache()  # MLX/CUDA otherwise keep the take's buffers cached until the next one
        if not x.size:
            raise SystemExit(f'Qwen3-TTS produced no audio for this line ({repo}).')
        return x, int(sr)
