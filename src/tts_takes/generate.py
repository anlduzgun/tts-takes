"""Turning the config into generation jobs, running them per engine, and measuring what came out."""

import importlib.util
import json
import os
import random
import re
import subprocess
import sys
import time

from .audio import measure
from .specs import find

# What a Kokoro voice reads to become a reference clip for Chatterbox (`ref = "kokoro:am_onyx@0.85"`).
# Written for this project; about ten seconds of calm, even speech.
REF_TEXT = (
    'Every evening the harbour grows quiet. The boats come in one by one, and the water settles into long, '
    'slow ripples. Somewhere a bell rings twice, and then there is only the wind.'
)


def ref_file(project, ref):
    m = re.fullmatch(r'kokoro:([a-z]{2}_[a-z]+)(?:@([\d.]+))?', ref)
    if not m:
        raise SystemExit(f'ref "{ref}": write kokoro:VOICE or kokoro:VOICE@SPEED, e.g. kokoro:am_onyx@0.85')
    voice, speed = m.group(1), float(m.group(2) or 1.0)
    return project.file('refs', f'{voice}@{speed:g}.wav'), voice, speed


def engine_python(project, engine):
    """Which Python runs an engine: the config's `python`, then $TTS_TAKES_<ENGINE>_PYTHON, then this Python if it has
    the engine installed, then .venv-<engine> in the folder tts-takes was installed from (an editable install).
    `project` may be None (`doctor` without a config): then only the environment variable and the lookup apply."""
    opts = project.engine_opts.get(engine, {}) if project else {}
    py = opts.get('python') or os.environ.get(f'TTS_TAKES_{engine.upper()}_PYTHON')
    if py:
        py = project.path(py) if project else os.path.abspath(os.path.expanduser(py))
        if not os.path.exists(py):
            raise SystemExit(f'{engine}: no Python at {py}')
        return py
    mod = find(engine).runtime.get('module')
    if mod is None or importlib.util.find_spec(mod):
        return sys.executable
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for cand in (
        os.path.join(repo, f'.venv-{engine}', 'bin', 'python'),
        os.path.join(repo, f'.venv-{engine}', 'Scripts', 'python.exe'),
    ):
        if os.path.exists(cand):
            return cand
    raise SystemExit(
        f'{engine} is not installed in this Python. Install it (see the README) or set `python` under '
        f'[engines.{engine}] in the config.'
    )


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
    log(
        f'{engine}: {len(jobs)} take(s) to generate'
        + ('' if py == sys.executable else f' (using {os.path.relpath(py, project.root)})')
    )
    if log is print:  # in a terminal: let the engine talk to the user directly (download questions, progress)
        if subprocess.call([py, '-m', 'tts_takes.worker', path]) != 0:
            raise SystemExit(f'{engine} failed (see above)')
        os.remove(path)
        return
    proc = subprocess.Popen(
        [py, '-m', 'tts_takes.worker', path],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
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


def resolve_ref(project, settings):
    """The settings an engine gets (a reference clip as an absolute path) and, if the clip still has to be made from a
    Kokoro voice, the job that makes it."""
    settings = dict(settings)
    ref = settings.get('ref')
    if not ref:
        return settings, None
    if ref.startswith('kokoro:'):
        f, voice, speed = ref_file(project, ref)
        settings['ref'] = f
        if os.path.exists(f):
            return settings, None
        return settings, {
            'text': REF_TEXT,
            'settings': {**find('kokoro').defaults, 'voice': voice, 'speed': speed},
            'seed': 0,
            'out': f,
            'label': f'reference clip {voice} at speed {speed:g}',
        }
    settings['ref'] = project.path(ref)
    if not os.path.exists(settings['ref']):
        raise SystemExit(f'reference clip not found: {ref}')
    return settings, None


def _job(
    project,
    line,
    variant,
    take,
    engine,
    settings,
    seed,
    text=None,
    phonemes=None,
    emphasis=None,
    by='config',
    note='',
    parent=None,
):
    """One generation job, carrying everything needed to record what was made."""
    from .project import spoken

    src = text if text is not None else line['text']
    say = spoken(src, project.pronounce)
    marks = [spoken(m, project.pronounce) for m in re.findall(r'\[\[(.+?)\]\]', src)]
    eng_settings, ref_job = resolve_ref(project, settings)
    job = {
        'text': say,
        'settings': eng_settings,
        'seed': int(seed),
        'out': project.file('audio', line['id'], variant + '.wav'),
        'label': f'{line["id"]} {variant}',
        'phonemes': phonemes or None,
        'emphasis': emphasis or {},
        'mark': ' '.join(marks) if marks else None,
        'meta': {
            'line': line['id'],
            'variant': variant,
            'take': take,
            'engine': engine,
            'settings': settings,
            'seed': int(seed),
            'text': say,
            'source_text': src,
            'phonemes': phonemes or None,
            'emphasis': emphasis or {},
            'by': by,
            'origin': note,
            'parent': parent,
        },
    }
    return job, ref_job


def plan(project, line_ids=None, take_names=None, force=False):
    """Jobs per engine for every (line, take) of the config without a file yet."""
    state = project.load('takes.json', {})
    per, refs = {}, {}
    for tname, t in project.takes.items():
        if take_names and tname not in take_names:
            continue
        for l in project.lines:
            if line_ids and l['id'] not in line_ids:
                continue
            have = state.get(l['id'], {}).get(tname)
            out = project.file('audio', l['id'], tname + '.wav')
            if have and os.path.exists(out) and not force and have.get('text') == l['spoken']:
                continue
            job, ref_job = _job(
                project,
                l,
                tname,
                tname,
                t['engine'],
                t['settings'],
                t['seed'] + _n(l['id']),
                emphasis=t.get('emphasis'),
                note=t.get('note', ''),
            )
            if ref_job:
                refs[ref_job['out']] = ref_job
            per.setdefault(t['engine'], []).append(job)
    return refs, per


def _n(lid):
    """A per-line seed offset, so lines do not all start from the same random state."""
    return sum((i + 1) * ord(c) for i, c in enumerate(lid)) % 997


def record(project, jobs):
    def apply(state):
        for j in jobs:
            if not os.path.exists(j['out']):
                continue
            m = j['meta']
            state.setdefault(m['line'], {})[m['variant']] = {
                **{k: v for k, v in m.items() if k not in ('line', 'variant')},
                'file': os.path.relpath(j['out'], project.out),
                'created': time.strftime('%Y-%m-%d %H:%M:%S'),
                **measure(j['out']),
            }

    project.update('takes.json', {}, apply)


class _Busy:
    """Leaves a note while generating, so the page can show that something (for example Claude) is making takes."""

    def __init__(self, project, by, labels):
        self.path, self.info = project.file('.busy.json'), {'by': by, 'what': labels, 'since': time.strftime('%H:%M:%S')}

    def __enter__(self):
        with open(self.path, 'w') as f:
            json.dump(self.info, f)

    def __exit__(self, *a):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass


class _GenLock:
    """One generation at a time across processes (page, Claude, terminal): two big models at once can exhaust memory."""

    def __init__(self, project):
        self.path = project.file('.generating')

    def __enter__(self):
        import fcntl

        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, 'w')
        fcntl.flock(self.f, fcntl.LOCK_EX)

    def __exit__(self, *a):
        self.f.close()


def _run(project, refs, per, log, by='config'):
    with _GenLock(project), _Busy(project, by, [j['label'] for js in per.values() for j in js]):
        if refs:
            run_engine(project, 'kokoro', list(refs.values()), log)
        for engine in sorted(per, key=lambda e: e != 'kokoro'):
            jobs = per[engine]
            try:
                run_engine(project, engine, jobs, log)
            finally:
                record(project, jobs)


def generate(project, line_ids=None, take_names=None, force=False, log=print):
    refs, per = plan(project, line_ids, take_names, force)
    total = sum(len(v) for v in per.values())
    if not total:
        log('nothing to generate: every line has every take (use --force to make them again)')
        return 0
    _run(project, refs, per, log)
    return total


def ensure_measured(project):
    """Takes made by an older version lack some measurements; add them (once)."""
    state = project.load('takes.json', {})
    todo = [
        (l, v) for l, vs in state.items() for v, f in vs.items() if 'pauses' not in f and os.path.exists(project.file(f['file']))
    ]
    if not todo:
        return

    def apply(st):
        for l, v in todo:
            if v in st.get(l, {}):
                st[l][v].update(measure(project.file(st[l][v]['file'])))

    project.update('takes.json', {}, apply)


def variant_info(project, line_id, name):
    """What a variant (or a take of the config) was made with."""
    rec = project.load('takes.json', {}).get(line_id, {}).get(name)
    take = (rec or {}).get('take') or name.split('~')[0]
    t = project.takes.get(take)
    if rec and rec.get('engine'):
        return {
            'take': take,
            'engine': rec['engine'],
            'settings': dict(rec['settings']),
            'seed': rec['seed'],
            'source_text': rec.get('source_text'),
            'phonemes': rec.get('phonemes'),
            'emphasis': dict(rec.get('emphasis') or {}),
        }
    if t:
        return {
            'take': take,
            'engine': t['engine'],
            'settings': dict(t['settings']),
            'seed': t['seed'] + _n(line_id),
            'source_text': None,
            'phonemes': None,
            'emphasis': dict(t.get('emphasis') or {}),
        }
    raise SystemExit(f'no take or variant "{name}" for line "{line_id}"')


def make_variant(
    project,
    line_id,
    base,
    settings=None,
    text=None,
    phonemes=None,
    emphasis=None,
    seed=None,
    by='page',
    note='',
    engine=None,
    log=print,
):
    """A new take of one line, starting from `base` (a take or an earlier variant) with some things changed.
    It is kept next to the others as TAKE~2, TAKE~3, ...  With nothing changed it is a re-roll with a new seed."""
    line = project.line(line_id)
    info = variant_info(project, line_id, base)
    eng = engine or info['engine']
    spec = find(eng)
    new = dict(info['settings']) if eng == info['engine'] else dict(spec.defaults)
    unknown = set(settings or {}) - set(spec.defaults)
    if unknown:
        raise SystemExit(f'{eng} has no setting {", ".join(sorted(unknown))} (it has: {", ".join(spec.defaults)})')
    new.update(settings or {})
    if phonemes and not spec.phonemes:
        raise SystemExit(f'{eng} cannot read phonemes')
    src = text if text is not None else (info['source_text'] or line['text'])
    ph = phonemes if phonemes is not None else (info['phonemes'] if text is None else None)
    emph = {**info['emphasis'], **(emphasis or {})}
    if seed is None:
        seed = info['seed'] if spec.deterministic else random.randrange(1, 2**31)
    unchanged = (
        eng == info['engine']
        and new == info['settings']
        and src == (info['source_text'] or line['text'])
        and ph == info['phonemes']
        and emph == info['emphasis']
    )
    if unchanged and spec.deterministic:
        raise SystemExit(f'{eng} reads a line the same way every time; change a setting, the text or the emphasis')
    state = project.load('takes.json', {}).get(line_id, {})
    take = info['take']
    k = 2
    while f'{take}~{k}' in state or os.path.exists(project.file('audio', line_id, f'{take}~{k}.wav')):
        k += 1
    v = f'{take}~{k}'
    job, ref_job = _job(
        project, line, v, take, eng, new, seed, text=src, phonemes=ph, emphasis=emph, by=by, note=note, parent=base
    )
    _run(project, {ref_job['out']: ref_job} if ref_job else {}, {eng: [job]}, log, by)
    if not os.path.exists(job['out']):
        raise SystemExit('generation produced no file')
    return v


def reroll(project, line_id, variant, log=print):
    """One more take like `variant` with a new seed."""
    return make_variant(project, line_id, variant, log=log)


def phonemize(project, engine, settings, text):
    """The engine's phonemes for a text (run in the engine's environment)."""
    from .project import spoken

    if not find(engine).phonemes:
        raise SystemExit(f'{engine} does not work with phonemes')
    opts = {k: v for k, v in project.engine_opts.get(engine, {}).items() if k != 'python'}
    out = subprocess.run(
        [
            engine_python(project, engine),
            '-m',
            'tts_takes.worker',
            '--phonemize',
            engine,
            json.dumps(opts),
            json.dumps(settings or {}),
            spoken(text, project.pronounce),
        ],
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        raise SystemExit(out.stderr.strip().splitlines()[-1] if out.stderr.strip() else 'phonemizing failed')
    return json.loads(out.stdout.strip().splitlines()[-1])['phonemes']


def list_voices(project, engine):
    """The engine's voice names (for engines with a list of voices), asked in the engine's own environment.
    Empty if it has none, is not installed, or its voice files are not downloaded yet."""
    if find(engine).voices != 'list':
        return []
    opts = {k: v for k, v in (project.engine_opts.get(engine, {}) if project else {}).items() if k != 'python'}
    try:
        py = engine_python(project, engine)
    except SystemExit:
        return []
    out = subprocess.run([py, '-m', 'tts_takes.worker', '--voices', engine, json.dumps(opts)], capture_output=True, text=True)
    if out.returncode != 0 or not out.stdout.strip():
        return []
    return json.loads(out.stdout.strip().splitlines()[-1])['voices']
