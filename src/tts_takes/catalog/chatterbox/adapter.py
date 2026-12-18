"""Chatterbox (Resemble AI, MIT; retired research code since August 2026, no longer maintained).

More natural rhythm than Kokoro; speaks in the voice of a short reference clip (`ref`) or its built-in voice. No speed
setting: a lower `cfg` gives a slower, more deliberate read, a higher `exaggeration` a livelier one. Every output carries
Resemble AI's inaudible Perth watermark, which marks it as AI-generated. This tool keeps it: after `deepen` changes the
audio, the watermark is applied again, and `tts-takes watermark FILE` checks any file for it.
"""

import gc
import os

import numpy as np
from tts_takes_engine import Engine, ask, fetch, log


def models_root():
    """The central model store. tts-takes always gives engine processes TTS_TAKES_MODELS_DIR; without it (an adapter
    run by hand), the default `<TTS_TAKES_HOME or ~/.tts-takes>/models`."""
    d = os.environ.get('TTS_TAKES_MODELS_DIR')
    if d:
        return os.path.abspath(os.path.expanduser(d))
    return os.path.join(os.path.expanduser(os.environ.get('TTS_TAKES_HOME') or '~/.tts-takes'), 'models')


class ChatterboxEngine(Engine):
    name = 'chatterbox'  # settings, controls, capabilities and model files: engine.toml next to this file

    def load(self):
        os.environ.setdefault('PYTORCH_ENABLE_MPS_FALLBACK', '1')
        import torch
        from chatterbox.tts import ChatterboxTTS

        self.torch = torch
        dev = self.options.get('device') or (
            'cuda' if torch.cuda.is_available() else 'mps' if torch.backends.mps.is_available() else 'cpu'
        )
        m = self.spec['models']
        weights = m['files']
        local = self.options.get('model_dir') or os.environ.get(m['dir_env'])
        # the central model store's folder for this model (where Model Hub downloads it)
        central = os.path.join(models_root(), self.name, m['hf_repo'].replace('/', '--'))
        if local:
            self.model = ChatterboxTTS.from_local(os.path.expanduser(local), dev)
        else:
            from tts_takes_engine.integrity import verify_snapshot

            folder = central if all(os.path.isfile(os.path.join(central, f)) for f in weights) else self._hf_weights(m, central)
            verify_snapshot(folder, m)
            self.model = ChatterboxTTS.from_local(folder, dev)
        # Chatterbox loads PerthNet itself; share that one instead of keeping a second copy in memory
        self.watermarker = getattr(self.model, 'watermarker', None)
        # generate() replaces conds when it receives a reference. Keep the original voice for later takes.
        self.builtin_voice = getattr(self.model, 'conds', None)

    def _hf_weights(self, m, central):
        """A folder with the weights of the pinned revision: an earlier download in the Hugging Face cache (HF_HOME),
        reused as it is; else a new download into the central model store, after asking. In an engine process tts-takes
        downloads it (this process has no internet); run by hand, this does."""
        from huggingface_hub import try_to_load_from_cache

        repo, weights, rev = m['hf_repo'], m['files'], m.get('revision')
        paths = [try_to_load_from_cache(repo, f, revision=rev) for f in weights]
        if all(isinstance(p, str) for p in paths):  # the weights of one fixed revision, from the cache on disk
            return os.path.dirname(paths[0])
        folder = fetch(repo)
        if folder:
            return folder
        from huggingface_hub import snapshot_download

        size = m.get('size', '')
        if not ask(
            f'Chatterbox needs its weights ({size}) from https://huggingface.co/{repo} '
            f'(licence: {self.spec.get("license", "see the model card")}). They go into {central}. Download?'
        ):
            raise SystemExit('Chatterbox weights missing; nothing downloaded.')
        log(f'downloading the Chatterbox weights ({size}); this takes a while')
        os.makedirs(central, exist_ok=True)
        snapshot_download(repo, revision=rev, local_dir=central, allow_patterns=list(weights))
        return central

    def synth(self, text, s, seed, phonemes=None):
        torch = self.torch
        torch.manual_seed(seed)
        with torch.inference_mode():  # keeps no autograd graph (it piles up on Apple Silicon MPS otherwise)
            if self.builtin_voice is not None and not s.get('ref'):
                self.model.conds = self.builtin_voice
            wav = self.model.generate(
                text,
                audio_prompt_path=s.get('ref'),
                exaggeration=float(s['exaggeration']),
                cfg_weight=float(s['cfg']),
                temperature=float(s['temperature']),
            )
        y = wav.squeeze().detach().cpu().numpy().astype(np.float32)
        del wav
        self._release()
        sr = self.model.sr
        d = float(s.get('deepen') or 1.0)
        if d != 1.0:
            if not 0.85 <= d <= 1.0:
                raise SystemExit('deepen must be between 0.85 and 1.0 (it slows and lowers the voice)')
            y = np.interp(np.arange(0, len(y) - 1, d), np.arange(len(y)), y).astype(np.float32)
            # resampling shifts every frequency, so mark the changed audio again
            if self.watermarker is None:
                import perth

                self.watermarker = perth.PerthImplicitWatermarker()
            y = np.asarray(self.watermarker.apply_watermark(y, sample_rate=sr), dtype=np.float32)
        return y, sr

    def _release(self):
        """Give the finished take's memory back: PyTorch otherwise keeps its MPS/CUDA blocks cached between takes."""
        torch = self.torch
        gc.collect()
        if hasattr(torch, 'mps') and torch.backends.mps.is_available():
            torch.mps.empty_cache()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
