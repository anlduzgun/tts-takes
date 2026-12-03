"""Turning the config into generation jobs, running them per engine, and measuring what came out."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import time

from .audio import measure
from .engines import engine_class

# What a Kokoro voice reads to become a reference clip for Chatterbox (`ref = "kokoro:am_onyx@0.85"`).
# Written for this project; about ten seconds of calm, even speech.
REF_TEXT = ('Every evening the harbour grows quiet. The boats come in one by one, and the water settles into long, '
            'slow ripples. Somewhere a bell rings twice, and then there is only the wind.')


def ref_file(project, ref):
    m = re.fullmatch(r'kokoro:([a-z]{2}_[a-z]+)(?:@([\d.]+))?', ref)
    if not m:
        raise SystemExit(f'ref "{ref}": write kokoro:VOICE or kokoro:VOICE@SPEED, e.g. kokoro:am_onyx@0.85')
    voice, speed = m.group(1), float(m.group(2) or 1.0)
    return project.file('refs', f'{voice}@{speed:g}.wav'), voice, speed


MODULES = {'kokoro': 'kokoro_onnx', 'chatterbox': 'chatterbox'}


def engine_python(project, engine):
    """Which Python runs an engine: the config's `python`, then $TTS_TAKES_<ENGINE>_PYTHON, then this Python if it has
    the engine installed, then .venv-<engine> in the folder tts-takes was installed from (an editable install)."""
    py = project.engine_opts.get(engine, {}).get('python') or os.environ.get(f'TTS_TAKES_{engine.upper()}_PYTHON')
    if py:
        py = project.path(py)
        if not os.path.exists(py):
            raise SystemExit(f'{engine}: no Python at {py}')
        return py
    mod = MODULES.get(engine)
    if mod is None or importlib.util.find_spec(mod):
        return sys.executable
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for cand in (os.path.join(repo, f'.venv-{engine}', 'bin', 'python'), os.path.join(repo, f'.venv-{engine}', 'Scripts', 'python.exe')):
        if os.path.exists(cand):
            return cand
    raise SystemExit(f'{engine} is not installed in this Python. Install it (see the README) or set `python` under '
                     f'[engines.{engine}] in the config.')


def run_engine(project, engine, jobs, log=print):
    """Run jobs for one engine, in this Python or in the engine's own environment."""
    if not jobs:
        return
    opts = project.engine_opts.get(engine, {})
    os.makedirs(project.file('.jobs'), exist_ok=True)
    path = project.file('.jobs', f'{engine}-{int(time.time() * 1000)}.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'engine': engine, 'options': {k: v for k, v in opts.items() if k != 'python'}, 'jobs': jobs}, f)
    py = engine_python(project, engine)
    log(f'{engine}: {len(jobs)} take(s) to generate' + ('' if py == sys.executable else f' (using {os.path.relpath(py, project.root)})'))
    if log is print:  # in a terminal: let the engine talk to the user directly (download questions, progress)
        if subprocess.call([py, '-m', 'tts_takes.worker', path]) != 0:
            raise SystemExit(f'{engine} failed (see above)')
        os.remove(path)
        return
    proc = subprocess.Popen([py, '-m', 'tts_takes.worker', path], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    tail = []
    for line in proc.stdout:
        line = line.rstrip()
        if line.startswith(f'[{engine}]'):
            log(line)
        if line:
            tail = (tail + [line])[-25:]
    if proc.wait() != 0:
        raise RuntimeError(f'{engine} failed:\n' + '\n'.join(tail))
    os.remove(path)


def plan(project, line_ids=None, take_names=None, force=False):
    """Jobs per engine for every (line, take) without a file yet."""
    state = project.load('takes.json', {})
    per = {}
    refs = {}
    for tname, t in project.takes.items():
        if take_names and tname not in take_names:
            continue
        settings = dict(t['settings'])
        if settings.get('ref', '') and settings['ref'].startswith('kokoro:'):
            f, voice, speed = ref_file(project, settings['ref'])
            if not os.path.exists(f):
                refs[f] = {'text': REF_TEXT, 'settings': {**engine_class('kokoro').settings, 'voice': voice, 'speed': speed},
                           'seed': 0, 'out': f, 'label': f'reference clip {voice} at speed {speed:g}'}
            settings['ref'] = f
        if settings.get('ref') and not settings['ref'].startswith('kokoro:') and not os.path.exists(settings['ref']) and settings['ref'] not in refs:
            raise SystemExit(f'take "{tname}": reference clip not found: {settings["ref"]}')
        for l in project.lines:
            if line_ids and l['id'] not in line_ids:
                continue
            have = state.get(l['id'], {}).get(tname)
            out = project.file('audio', l['id'], tname + '.wav')
            if have and os.path.exists(out) and not force and have.get('text') == l['spoken']:
                continue
            per.setdefault(t['engine'], []).append({'text': l['spoken'], 'settings': settings, 'seed': t['seed'] + _n(l['id']),
                                                    'out': out, 'label': f'{l["id"]} {tname}', 'line': l['id'], 'take': tname,
                                                    'variant': tname})
    return refs, per


def _n(lid):
    """A per-line seed offset, so lines do not all start from the same random state."""
    return sum((i + 1) * ord(c) for i, c in enumerate(lid)) % 997


def record(project, jobs):
    state = project.load('takes.json', {})
    for j in jobs:
        if not os.path.exists(j['out']):
            continue
        m = measure(j['out'])
        state.setdefault(j['line'], {})[j['variant']] = {
            'take': j['take'], 'file': os.path.relpath(j['out'], project.out), 'seed': j['seed'], 'text': j['text'],
            'created': time.strftime('%Y-%m-%d %H:%M:%S'), **m}
    project.save('takes.json', state)


def generate(project, line_ids=None, take_names=None, force=False, log=print):
    refs, per = plan(project, line_ids, take_names, force)
    if refs:
        run_engine(project, 'kokoro', list(refs.values()), log)
    total = sum(len(v) for v in per.values())
    if not total:
        log('nothing to generate: every line has every take (use --force to make them again)')
    # one engine at a time: two big models at once can exhaust memory
    for engine in sorted(per, key=lambda e: e != 'kokoro'):
        jobs = per[engine]
        try:
            run_engine(project, engine, jobs, log)
        finally:
            record(project, jobs)
    return total


def reroll(project, line_id, variant, log=print):
    """Another take of one line with the same settings and a new seed, kept next to the others as TAKE~2, TAKE~3, ..."""
    take = variant.split('~')[0]
    t = project.takes.get(take)
    line = next((l for l in project.lines if l['id'] == line_id), None)
    if not t or not line:
        raise SystemExit(f'no take "{take}" or no line "{line_id}"')
    if engine_class(t['engine']).deterministic:
        raise SystemExit(f'{t["engine"]} reads a line the same way every time; change the take\'s settings instead of re-rolling')
    state = project.load('takes.json', {})
    k = 2
    while f'{take}~{k}' in state.get(line_id, {}) or os.path.exists(project.file('audio', line_id, f'{take}~{k}.wav')):
        k += 1
    settings = dict(t['settings'])
    if settings.get('ref', '') and settings['ref'].startswith('kokoro:'):
        settings['ref'] = ref_file(project, settings['ref'])[0]
    v = f'{take}~{k}'
    job = {'text': line['spoken'], 'settings': settings, 'seed': t['seed'] + _n(line_id) + 1000 * (k - 1),
           'out': project.file('audio', line_id, v + '.wav'), 'label': f'{line_id} {v}', 'line': line_id, 'take': take, 'variant': v}
    try:
        run_engine(project, t['engine'], [job], log)
    finally:
        record(project, [job])
    return v
