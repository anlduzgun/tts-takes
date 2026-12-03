"""Runs one engine over a list of jobs. Started as `python -m tts_takes.worker JOBS.json`, usually by the main command in
the engine's own Python environment (Kokoro and Chatterbox cannot share one).

`python -m tts_takes.worker --phonemize ENGINE OPTIONS_JSON SETTINGS_JSON TEXT` prints the engine's phonemes for TEXT as JSON.
"""

import json
import os
import re
import sys
import time

import numpy as np
import soundfile as sf

from .audio import trim
from .engines import engine_class
from .specs import find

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


def run(jobs_path):
    with open(jobs_path, encoding='utf-8') as f:
        spec = json.load(f)
    eng = engine_class(spec['engine'])(spec.get('options', {}))
    t0 = time.time()
    eng.load()
    print(f'[{spec["engine"]}] model ready in {time.time() - t0:.0f} s', flush=True)
    for i, j in enumerate(spec['jobs']):
        t0 = time.time()
        out = eng.synth(j['text'], j['settings'], j['seed'], phonemes=j.get('phonemes') or None)
        x, sr = out[0], out[1]
        extra = ''
        emph = j.get('emphasis') or {}
        if (emph.get('gain_db') or emph.get('pause_ms')) and j.get('mark'):
            if not find(spec['engine']).timed:
                extra = '  (emphasis skipped: this engine gives no word timings)'
            else:
                span = find_span(words_from_timings(out[2]), eng.phonemize(j['mark'], j['settings']))
                if span:
                    x = emphasize(
                        x, sr, *span, gain_db=float(emph.get('gain_db') or 0), pause_ms=float(emph.get('pause_ms') or 0)
                    )
                else:
                    extra = '  (emphasis skipped: marked words not found in the reading)'
        y = trim(x, sr)
        os.makedirs(os.path.dirname(j['out']), exist_ok=True)
        tmp = j['out'] + '.part.wav'
        sf.write(tmp, y, sr, subtype='PCM_16')
        os.replace(tmp, j['out'])
        print(
            f'[{spec["engine"]}] {i + 1}/{len(spec["jobs"])}  {j["label"]}  {len(y) / sr:.2f} s'
            f'  ({time.time() - t0:.1f} s){extra}',
            flush=True,
        )


def phonemize(engine, options_json, settings_json, text):
    eng = engine_class(engine)(json.loads(options_json))
    eng.load()
    settings = {**find(engine).defaults, **json.loads(settings_json)}
    print(json.dumps({'phonemes': eng.phonemize(text, settings)}, ensure_ascii=False), flush=True)


def voices(engine, options_json):
    print(json.dumps({'voices': engine_class(engine)(json.loads(options_json)).list_voices()}), flush=True)


if __name__ == '__main__':
    if sys.argv[1] == '--phonemize':
        phonemize(*sys.argv[2:6])
    elif sys.argv[1] == '--voices':
        voices(*sys.argv[2:4])
    else:
        run(sys.argv[1])
