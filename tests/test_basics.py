"""Run with: python -m pytest tests   (or python tests/test_basics.py)"""
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
from tts_takes.audio import gain_for, loudness, trim  # noqa: E402
from tts_takes.project import parse_script, spoken  # noqa: E402


def test_script():
    lines = parse_script('# c\n\n[open]  Hello [[there]].\n  Second line. | max 2.5\n[x] [[Lean]] first.\n')
    assert [l['id'] for l in lines] == ['open', '02', 'x']
    assert lines[1] == {'id': '02', 'text': 'Second line.', 'max': 2.5}
    assert lines[2]['text'] == '[[Lean]] first.'


def test_spoken():
    assert spoken('At [[300,000]] km.', {'300,000': 'three hundred thousand'}) == 'At three hundred thousand km.'


def test_loudness_of_a_sine():
    sr = 48000
    t = np.arange(sr * 3) / sr
    x = (0.5 * np.sin(2 * math.pi * 1000 * t)).astype(np.float32)
    # a full-scale 1 kHz sine reads -3.01 LUFS; at half amplitude, 6.02 dB lower
    assert abs(loudness(x, sr) - (-3.01 - 6.02)) < 0.1


def test_gain_respects_ceiling():
    assert gain_for({'lufs': -30.0, 'peak_db': -3.0}, -18.0) == round(10 ** (2 / 20), 3)


def test_trim():
    sr = 1000
    x = np.concatenate([np.zeros(500), np.ones(200) * 0.5, np.zeros(800)]).astype(np.float32)
    assert 200 < len(trim(x, sr)) < 400


if __name__ == '__main__':
    for k, f in list(globals().items()):
        if k.startswith('test_'):
            f()
            print('ok', k)
