"""What happens to a reading inside the engine process: emphasis on the marked words, trimming, writing the file."""

import os
import re
import time

import numpy as np
import soundfile as sf

STRESS = re.compile(r'[ˈˌː.,!?;:—…"“”()\-]')


def words_from_timings(timings):
    """Group phoneme timings into words: [(phonemes, start, end, gap_start)], gap_start = where the space before it began."""
    words, cur, gap = [], [], None
    for ch, a, b in timings + [(' ', None, None)]:
        if ch == ' ':
            if cur:
                core = [(c, s, e) for c, s, e in cur if not STRESS.fullmatch(c)] or cur
                words.append((''.join(c for c, _, _ in cur), core[0][1], core[-1][2], gap if gap is not None else core[0][1]))
                cur = []
            gap = a
        else:
            cur.append((ch, a, b))
    return words


def find_span(words, mark_phonemes):
    """Where the marked phrase is: the last run of words whose phonemes (stress marks ignored) match it."""
    want = [STRESS.sub('', w) for w in mark_phonemes.split()]
    have = [STRESS.sub('', w[0]) for w in words]
    for i in range(len(have) - len(want), -1, -1):
        if have[i : i + len(want)] == want:
            return words[i][3], words[i][1], words[i + len(want) - 1][2]
    return None


def emphasize(x, sr, gap, start, end, gain_db=0.0, pause_ms=0.0):
    """Raise the level of [start, end] by gain_db (with 25 ms ramps) and put pause_ms of silence before it."""
    y = x.astype(np.float32).copy()
    a, b, r = int(start * sr), int(end * sr), int(0.025 * sr)
    if gain_db:
        env = np.ones(len(y), np.float32)
        g = 10 ** (gain_db / 20)
        env[a:b] = g
        lo = max(0, a - r)
        env[lo:a] = np.linspace(1, g, a - lo)
        hi = min(len(y), b + r)
        env[b:hi] = np.linspace(g, 1, hi - b)
        y *= env
    if pause_ms:
        cut = int(((gap + start) / 2 if gap is not None and gap < start else start) * sr)
        y = np.concatenate([y[:cut], np.zeros(int(pause_ms / 1000 * sr), np.float32), y[cut:]])
    peak = float(np.abs(y).max()) if len(y) else 0
    return y / peak * 0.98 if peak > 0.98 else y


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


def render(engine, job, timed):
    """Read one job ({text, settings, seed, phonemes, emphasis, mark, out}) with a loaded engine and write job['out'].
    Returns {duration, seconds, note}; note says why an emphasis was skipped, if it was."""
    t0 = time.time()
    out = engine.synth(job['text'], job['settings'], job['seed'], phonemes=job.get('phonemes') or None)
    x, sr = out[0], out[1]
    note = ''
    emph = job.get('emphasis') or {}
    if (emph.get('gain_db') or emph.get('pause_ms')) and job.get('mark'):
        if not timed:
            note = 'emphasis skipped: this engine gives no word timings'
        else:
            span = find_span(words_from_timings(out[2]), engine.phonemize(job['mark'], job['settings']))
            if span:
                x = emphasize(x, sr, *span, gain_db=float(emph.get('gain_db') or 0), pause_ms=float(emph.get('pause_ms') or 0))
            else:
                note = 'emphasis skipped: marked words not found in the reading'
    y = trim(np.asarray(x, dtype=np.float32), sr)
    os.makedirs(os.path.dirname(job['out']), exist_ok=True)
    tmp = job['out'] + '.part.wav'
    sf.write(tmp, y, sr, subtype='PCM_16')
    os.replace(tmp, job['out'])
    return {'duration': len(y) / sr, 'seconds': time.time() - t0, 'note': note}
