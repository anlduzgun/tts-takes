"""Chatterbox (Resemble AI, MIT; retired research code since August 2026, no longer maintained).

More natural rhythm than Kokoro; speaks in the voice of a short reference clip (`ref`) or its built-in voice. No speed
setting: a lower `cfg` gives a slower, more deliberate read, a higher `exaggeration` a livelier one. Every output carries
Resemble AI's inaudible Perth watermark, which marks it as AI-generated. This tool keeps it: after `deepen` changes the
audio, the watermark is applied again, and `tts-takes watermark FILE` checks any file for it.
"""

import os

import numpy as np

from . import Engine, ask

REPO = 'ResembleAI/chatterbox'
WEIGHTS = ['ve.safetensors', 't3_cfg.safetensors', 's3gen.safetensors', 'tokenizer.json', 'conds.pt']


class ChatterboxEngine(Engine):
    name = 'chatterbox'
    settings = {'ref': None, 'exaggeration': 0.5, 'cfg': 0.5, 'temperature': 0.8, 'deepen': 1.0}
    controls = {
        'ref': {
            'kind': 'ref',
            'help': 'Voice to speak in: a ~10 s .wav, "kokoro:VOICE@SPEED" (made locally from a '
            'synthetic voice), or empty for the built-in voice. Real people only with consent.',
        },
        'exaggeration': {
            'kind': 'range',
            'min': 0.25,
            'max': 2.0,
            'step': 0.05,
            'help': 'Liveliness and emotion. 0.3-0.5 calm, 0.7+ dramatic; high values also speed up.',
        },
        'cfg': {
            'kind': 'range',
            'min': 0.0,
            'max': 1.0,
            'step': 0.05,
            'help': 'How closely it follows the text and reference. Lower = slower, more deliberate (0.25 worked '
            'for slow documentary narration); 0 ignores the reference accent.',
        },
        'temperature': {
            'kind': 'range',
            'min': 0.3,
            'max': 1.5,
            'step': 0.05,
            'help': 'Randomness. Lower = steadier and flatter, higher = more varied, more mistakes.',
        },
        'deepen': {
            'kind': 'range',
            'min': 0.85,
            'max': 1.0,
            'step': 0.01,
            'help': 'Below 1: play slower and lower by that factor (0.95 = 5%). The watermark is applied again.',
        },
    }

    def load(self):
        os.environ.setdefault('PYTORCH_ENABLE_MPS_FALLBACK', '1')
        import perth
        import torch
        from chatterbox.tts import ChatterboxTTS

        self.torch = torch
        dev = self.options.get('device') or (
            'cuda' if torch.cuda.is_available() else 'mps' if torch.backends.mps.is_available() else 'cpu'
        )
        local = self.options.get('model_dir') or os.environ.get('TTS_TAKES_CHATTERBOX_DIR')
        if local:
            self.model = ChatterboxTTS.from_local(os.path.expanduser(local), dev)
        else:
            from huggingface_hub import try_to_load_from_cache

            if any(not isinstance(try_to_load_from_cache(REPO, f), str) for f in WEIGHTS):
                if not ask(
                    'Chatterbox needs its weights (about 3 GB) from https://huggingface.co/%s (licence: MIT). '
                    'They go into the Hugging Face cache (HF_HOME). Download?' % REPO
                ):
                    raise SystemExit('Chatterbox weights missing; nothing downloaded.')
            self.model = ChatterboxTTS.from_pretrained(dev)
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
