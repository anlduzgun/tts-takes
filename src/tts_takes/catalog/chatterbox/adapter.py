"""Chatterbox (Resemble AI, MIT; retired research code since August 2026, no longer maintained).

More natural rhythm than Kokoro; speaks in the voice of a short reference clip (`ref`) or its built-in voice. No speed
setting: a lower `cfg` gives a slower, more deliberate read, a higher `exaggeration` a livelier one. Every output carries
Resemble AI's inaudible Perth watermark, which marks it as AI-generated. This tool keeps it: after `deepen` changes the
audio, the watermark is applied again, and `tts-takes watermark FILE` checks any file for it.
"""

import os

import numpy as np
from tts_takes_engine import Engine, ask, log


class ChatterboxEngine(Engine):
    name = 'chatterbox'  # settings, controls, capabilities and model files: engine.toml next to this file

    def load(self):
        os.environ.setdefault('PYTORCH_ENABLE_MPS_FALLBACK', '1')
        import perth
        import torch
        from chatterbox.tts import ChatterboxTTS

        self.torch = torch
        dev = self.options.get('device') or (
            'cuda' if torch.cuda.is_available() else 'mps' if torch.backends.mps.is_available() else 'cpu'
        )
        m = self.spec['models']
        repo, weights, rev = m['hf_repo'], m['files'], m.get('revision')
        local = self.options.get('model_dir') or os.environ.get(m['dir_env'])
        if local:
            self.model = ChatterboxTTS.from_local(os.path.expanduser(local), dev)
        else:
            from huggingface_hub import hf_hub_download, try_to_load_from_cache

            if any(not isinstance(try_to_load_from_cache(repo, f, revision=rev), str) for f in weights):
                size = m.get('size', '')
                if not ask(
                    f'Chatterbox needs its weights ({size}) from https://huggingface.co/{repo} '
                    f'(licence: {self.spec.get("license", "see the model card")}). '
                    'They go into the Hugging Face cache (HF_HOME). Download?'
                ):
                    raise SystemExit('Chatterbox weights missing; nothing downloaded.')
                log(f'downloading the Chatterbox weights ({size}); this takes a while')
            # the weights of one fixed revision (from_pretrained would take whatever is newest)
            paths = [hf_hub_download(repo, f, revision=rev) for f in weights]
            self.model = ChatterboxTTS.from_local(os.path.dirname(paths[0]), dev)
        self.watermarker = perth.PerthImplicitWatermarker()

    def synth(self, text, s, seed, phonemes=None):
        torch = self.torch
        torch.manual_seed(seed)
        wav = self.model.generate(
            text,
            audio_prompt_path=s.get('ref'),
            exaggeration=float(s['exaggeration']),
            cfg_weight=float(s['cfg']),
            temperature=float(s['temperature']),
        )
        y = wav.squeeze().detach().cpu().numpy().astype(np.float32)
        sr = self.model.sr
        d = float(s.get('deepen') or 1.0)
        if d != 1.0:
            if not 0.85 <= d <= 1.0:
                raise SystemExit('deepen must be between 0.85 and 1.0 (it slows and lowers the voice)')
            y = np.interp(np.arange(0, len(y) - 1, d), np.arange(len(y)), y).astype(np.float32)
            # resampling shifts every frequency, so mark the changed audio again
            y = np.asarray(self.watermarker.apply_watermark(y, sample_rate=sr), dtype=np.float32)
        return y, sr
