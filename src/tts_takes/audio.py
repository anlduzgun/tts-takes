"""Small audio helpers: trimming silence, loudness (ITU-R BS.1770 / EBU R128), a waveform outline for the page."""

import math

import numpy as np
import soundfile as sf
from scipy.signal import lfilter


def trim(x, sr, head=0.03, tail=0.12):
    """Cut silence before the first and after the last sound, keep a short tail, fade the edges."""
    env = np.abs(x)
    if env.size == 0:
        return x
    thr = max(0.004, env.max() * 0.012)
    idx = np.nonzero(env > thr)[0]
    if len(idx) == 0:
        return x
    a, b = max(0, idx[0] - int(head * sr)), min(len(x), idx[-1] + int(tail * sr))
    y = x[a:b].astype(np.float32).copy()
    n = min(int(0.008 * sr), len(y) // 2)
    if n:
        y[:n] *= np.linspace(0, 1, n)
        y[-n:] *= np.linspace(1, 0, n)
    return y


def _k_weighting(sr):
    """The two K-weighting filters of BS.1770 for any sample rate (the formulation used by libebur128); at 48 kHz
    they reproduce the coefficients printed in the standard."""
    k = math.tan(math.pi * 1681.974450955533 / sr)
    q = 0.7071752369554196
    vh = 10 ** (3.999843853973347 / 20)
    vb = vh**0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf = (
        np.array([vh + vb * k / q + k * k, 2 * (k * k - vh), vh - vb * k / q + k * k]) / a0,
        np.array([1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]),
    )
    k = math.tan(math.pi * 38.13547087602444 / sr)
    q = 0.5003270373238773
    a0 = 1 + k / q + k * k
    hp = (np.array([1.0, -2.0, 1.0]), np.array([1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]))
    return shelf, hp


def loudness(x, sr):
    """Integrated loudness in LUFS of a mono signal (gated, BS.1770-4). Clips shorter than one block are measured whole."""
    y = x.astype(np.float64)
    for b, a in _k_weighting(sr):
        y = lfilter(b, a, y)
    blk, hop = int(0.4 * sr), int(0.1 * sr)
    if len(y) < blk:
        ms = np.array([np.mean(y * y)])
    else:
        ms = np.array([np.mean(y[i : i + blk] ** 2) for i in range(0, len(y) - blk + 1, hop)])
    lk = -0.691 + 10 * np.log10(ms + 1e-12)
    g = ms[lk > -70]
    if g.size == 0:
        return -70.0
    rel = -0.691 + 10 * math.log10(g.mean()) - 10
    g = ms[(lk > -70) & (lk > rel)]
    return float(-0.691 + 10 * math.log10(g.mean())) if g.size else -70.0


def outline(x, n=120):
    """Peak level in n equal slices, for drawing a waveform."""
    if len(x) == 0:
        return [0] * n
    edges = np.linspace(0, len(x), n + 1).astype(int)
    m = max(float(np.abs(x).max()), 1e-6)
    return [round(float(np.abs(x[a:b]).max()) / m, 3) if b > a else 0 for a, b in zip(edges[:-1], edges[1:], strict=True)]


def read_mono(path):
    x, sr = sf.read(path, dtype='float32', always_2d=True)
    return x.mean(1), sr


def pitch_track(x, sr, hop=0.01, win=0.04, lo=60, hi=320):
    """Rough fundamental frequency every 10 ms by autocorrelation (0 where unvoiced or quiet)."""
    n, h = int(sr * win), int(sr * hop)
    if len(x) < n:
        return np.zeros(0)
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::h].astype(np.float64)
    frames = frames - frames.mean(1, keepdims=True)
    rms = np.sqrt((frames**2).mean(1))
    spec = np.fft.rfft(frames, 2 * n)
    ac = np.fft.irfft(spec * np.conj(spec))[:, :n]
    ac /= ac[:, :1] + 1e-12
    a, b = int(sr / hi), int(sr / lo)
    j = a + ac[:, a:b].argmax(1)
    ok = (ac[np.arange(len(j)), j] > 0.45) & (rms > max(0.01, rms.max() * 0.08))
    return np.where(ok, sr / j, 0.0)


def pauses(x, sr, min_len=0.12):
    """Silences inside the speech, as (start_s, length_s)."""
    h = int(sr * 0.01)
    env = np.array([np.abs(x[i : i + h]).max() for i in range(0, len(x) - h, h)]) if len(x) > h else np.zeros(0)
    if env.size == 0:
        return []
    quiet = env < max(0.01, env.max() * 0.04)
    out, start = [], None
    for i, q in enumerate(quiet):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if start > 0 and (i - start) * 0.01 >= min_len:
                out.append((round(start * 0.01, 2), round((i - start) * 0.01, 2)))
            start = None
    return out


def measure(path):
    x, sr = read_mono(path)
    peak = float(np.abs(x).max()) if len(x) else 0.0
    f0 = pitch_track(x, sr)
    v = f0[f0 > 0]
    if v.size > 5:
        semis = 12 * np.log2(np.percentile(v, 90) / np.percentile(v, 10))
        pitch = {'pitch_hz': round(float(np.median(v)), 1), 'pitch_range_st': round(float(semis), 1)}
    else:
        pitch = {'pitch_hz': None, 'pitch_range_st': None}
    return {
        'dur': round(len(x) / sr, 3),
        'lufs': round(loudness(x, sr), 1),
        'peak_db': round(20 * math.log10(max(peak, 1e-6)), 1),
        'pauses': pauses(x, sr),
        **pitch,
        'outline': outline(x),
    }


def gain_for(m, target_lufs, ceiling_db=-1.0):
    """Linear gain that brings a take to the target loudness without its peak going above the ceiling."""
    g = target_lufs - m['lufs']
    g = min(g, ceiling_db - m['peak_db'])
    return round(10 ** (g / 20), 3)
