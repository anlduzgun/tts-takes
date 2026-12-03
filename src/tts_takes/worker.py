"""Runs one engine over a list of jobs. Started as `python -m tts_takes.worker JOBS.json`, usually by the main command in
the engine's own Python environment (Kokoro and Chatterbox cannot share one)."""
import json
import os
import sys
import time

import soundfile as sf

from .audio import trim
from .engines import engine_class


def run(jobs_path):
    with open(jobs_path, encoding='utf-8') as f:
        spec = json.load(f)
    eng = engine_class(spec['engine'])(spec.get('options', {}))
    t0 = time.time()
    eng.load()
    print(f'[{spec["engine"]}] model ready in {time.time() - t0:.0f} s', flush=True)
    for i, j in enumerate(spec['jobs']):
        t0 = time.time()
        x, sr = eng.synth(j['text'], j['settings'], j['seed'])
        y = trim(x, sr)
        os.makedirs(os.path.dirname(j['out']), exist_ok=True)
        tmp = j['out'] + '.part.wav'
        sf.write(tmp, y, sr, subtype='PCM_16')
        os.replace(tmp, j['out'])
        print(f'[{spec["engine"]}] {i + 1}/{len(spec["jobs"])}  {j["label"]}  {len(y) / sr:.2f} s  ({time.time() - t0:.1f} s)', flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
