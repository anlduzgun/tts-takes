"""Turning the config into generation jobs, running them per engine, and measuring what came out."""

import importlib.util
import json
import os
import random
import re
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
    """Which Python runs an engine: the config's `python`, then $TTS_TAKES_<ENGINE>_PYTHON, then the environment
    `tts-takes engine add` made (~/.tts-takes/engines/<engine>/venv), then this Python if it has the engine installed.
    `project` may be None (`doctor` without a config): then only the environment variable and the lookup apply."""
    opts = project.engine_opts.get(engine, {}) if project else {}
    py = opts.get('python') or os.environ.get(f'TTS_TAKES_{engine.upper()}_PYTHON')
    if py:
        py = project.path(py) if project else os.path.abspath(os.path.expanduser(py))
        if not os.path.exists(py):
            raise SystemExit(f'{engine}: no Python at {py}')
        return py
    from .manage import venv_python

    py = venv_python(engine)
    if py:  # added with `tts-takes engine add`
        return py
    mod = find(engine).runtime.get('module')
    if mod is None or importlib.util.find_spec(mod):
        return sys.executable
    raise SystemExit(
        f'{engine} is not installed. Add it with `tts-takes engine add {engine}`, or set `python` under '
        f'[engines.{engine}] in the config.'
    )


def engine_process(project, engine):
    """The engine's long-lived process (started on first use; see engine_client.py)."""
    from .engine_client import Engine

    opts = project.engine_opts.get(engine, {}) if project else {}
    return Engine(engine, find(engine), engine_python(project, engine), opts)


def _load_builtin_engine(spec, options=None):
    """Instantiate a lightweight builtin/cloud engine adapter in-process without polluting sys.modules['adapter']."""
    mod_name, _, cls_name = spec.adapter.partition(':')
    if spec.folder:
        path = os.path.join(spec.folder, mod_name + '.py')
        unique = f'_tts_takes_builtin_{re.sub(r"[^A-Za-z0-9_]", "_", spec.name)}'
        module = sys.modules.get(unique)
        if module is None:
            loader_spec = importlib.util.spec_from_file_location(unique, path)
            if loader_spec is None or loader_spec.loader is None:
                raise SystemExit(f'{spec.name}: could not load adapter from {path}')
            module = importlib.util.module_from_spec(loader_spec)
            sys.modules[unique] = module
            loader_spec.loader.exec_module(module)
        cls = getattr(module, cls_name)
    else:
        from .engines import load_class

        cls = load_class(spec.adapter)
    eng = cls(options or {})
    eng.spec = spec.data
    return eng


def run_engine(project, engine, jobs, log=print):
    """Read jobs with one engine: in-process for lightweight builtin/cloud engines, or in its own isolated process."""
    if not jobs:
        return
    spec = find(engine)
    opts = project.engine_opts.get(engine, {}) if project else {}
    if spec.runtime.get('kind') == 'builtin':
        from tts_takes_engine.audio import render

        log(f'{engine}: {len(jobs)} take(s) to generate ({spec.provider_type})')
        eng = _load_builtin_engine(spec, opts)
        t0 = time.time()
        eng.load()
        log(f'[{engine}] ready in {time.time() - t0:.1f} s')
        for i, j in enumerate(jobs):
            r = render(eng, j, spec.timed)
            log(
                f'[{engine}] {i + 1}/{len(jobs)}  {j["label"]}  {r["duration"]:.2f} s  ({r["seconds"]:.1f} s)'
                + (f'  ({r["note"]})' if r['note'] else '')
            )
        return

    from .engine_client import terminal_asker

    proc = engine_process(project, engine)
    log(
        f'{engine}: {len(jobs)} take(s) to generate'
        + ('' if proc.python == sys.executable else f' (using {os.path.relpath(proc.python, project.root)})')
    )
    ask, say = terminal_asker(log), (lambda m: log(f'[{engine}] {m}'))
    from .models import ensure

    ensure(proc.spec, opts, ask, say)  # plain model files, asked and checked here
    conn = proc.connect()
    try:
        r = proc.call('load', on_log=say, on_ask=ask, conn=conn)
        log(f'[{engine}] model ready in {r["seconds"]:.0f} s' if r['fresh'] else f'[{engine}] model already loaded')
        for i, j in enumerate(jobs):
            r = proc.call('synth', on_log=say, on_ask=ask, conn=conn, job=j)
            log(
                f'[{engine}] {i + 1}/{len(jobs)}  {j["label"]}  {r["duration"]:.2f} s  ({r["seconds"]:.1f} s)'
                + (f'  ({r["note"]})' if r['note'] else '')
            )
    finally:
        conn.close()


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
            'provider_type': find(engine).provider_type,
            'settings': settings,
            'seed': int(seed),
            'text': say,
            'source_text': src,
            'line_text': line['text'],  # the script's text when it was made: a take of an older text is marked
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
    state = project.store.takes()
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
    records = []
    for j in jobs:
        if not os.path.exists(j['out']):
            continue
        m = j['meta']
        rec = {
            **{k: v for k, v in m.items() if k not in ('line', 'variant')},
            'file': os.path.relpath(j['out'], project.out),
            'created': time.strftime('%Y-%m-%d %H:%M:%S'),
            **measure(j['out']),
        }
        records.append((m['line'], m['variant'], rec))
    if records:
        project.store.add_takes(records)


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


def free_name(project, line_id, take):
    """The next unused TAKE~k of a line."""
    state, k = project.store.takes_of(line_id), 2
    while f'{take}~{k}' in state or os.path.exists(project.file('audio', line_id, f'{take}~{k}.wav')):
        k += 1
    return f'{take}~{k}'


def keep_outdated(project, line_ids=None, take_names=None, log=print):
    """A take of the config follows the script. When a line's text changed, the take of the old text is kept under
    the next free name (TAKE~k, with its pick, note and hidden state) before the take is made again."""
    kept = []
    for l in project.lines:
        if line_ids and l['id'] not in line_ids:
            continue
        for tname in project.takes:
            if take_names and tname not in take_names:
                continue
            rec = project.store.take(l['id'], tname)
            if rec and rec.get('text') != l['spoken'] and os.path.exists(project.file(rec['file'])):
                new = free_name(project, l['id'], tname)
                project.store.rename_take(l['id'], tname, new, why="the line's text changed")
                log(f'{l["id"]}: kept the take of the old text as {new}')
                kept.append((l['id'], new))
    return kept


def generate(project, line_ids=None, take_names=None, force=False, log=print):
    keep_outdated(project, line_ids, take_names, log)
    refs, per = plan(project, line_ids, take_names, force)
    total = sum(len(v) for v in per.values())
    if not total:
        log('nothing to generate: every line has every take (use --force to make them again)')
        return 0
    _run(project, refs, per, log)
    return total


def ensure_measured(project):
    """Takes made by an older version lack some measurements; add them (once)."""
    state = project.store.takes()
    todo = {
        (l, v): project.file(f['file'])
        for l, vs in state.items()
        for v, f in vs.items()
        if 'pauses' not in f and os.path.exists(project.file(f['file']))
    }
    if todo:
        project.store.add_measurements({k: measure(path) for k, path in todo.items()})


def variant_info(project, line_id, name):
    """What a variant (or a take of the config) was made with."""
    rec = project.store.take(line_id, name)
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
    take = info['take']
    v = free_name(project, line_id, take)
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
    return engine_process(project, engine).call('phonemize', text=spoken(text, project.pronounce), settings=settings or {})[
        'phonemes'
    ]


def list_voices(project, engine):
    """The engine's voice names (for engines with a list of voices), asked in the engine's own environment.
    Empty if it has none, is not installed, or its voice files are not downloaded yet."""
    spec = find(engine)
    if spec.voices != 'list':
        return []
    if spec.runtime.get('kind') == 'builtin':
        try:
            opts = project.engine_opts.get(engine, {}) if project else {}
            return list(_load_builtin_engine(spec, opts).list_voices())
        except Exception:
            return []
    from .engine_client import EngineError

    try:
        return engine_process(project, engine).call('voices')['voices']
    except (SystemExit, EngineError, ConnectionError, OSError):
        return []


def synth_single(
    project,
    engine,
    text,
    settings=None,
    seed=None,
    out_path=None,
    emphasis=None,
    phonemes=None,
    label='cell',
    by='notebook',
    log=print,
):
    """Synthesize one standalone clip (used by Audio Lab Notebook cells and voice auditions) and return measurements."""
    from .project import spoken

    spec = find(engine)
    merged = dict(spec.defaults)
    for k, v in (settings or {}).items():
        if k not in spec.defaults:
            raise SystemExit(f'{engine} has no setting "{k}" (valid: {", ".join(spec.defaults)})')
        merged[k] = v
    if seed is None:
        seed = 0 if spec.deterministic else random.randrange(1, 2**31)
    say = spoken(text, project.pronounce if project else {})
    marks = [spoken(m, project.pronounce if project else {}) for m in re.findall(r'\[\[(.+?)\]\]', text)]
    eng_settings, ref_job = resolve_ref(project, merged) if project else (dict(merged), None)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    job = {
        'text': say,
        'settings': eng_settings,
        'seed': int(seed),
        'out': out_path,
        'label': label,
        'phonemes': phonemes or None,
        'emphasis': emphasis or {},
        'mark': ' '.join(marks) if marks else None,
    }
    if project:
        with _GenLock(project), _Busy(project, by, [label]):
            if ref_job:
                run_engine(project, 'kokoro', [ref_job], log)
            run_engine(project, engine, [job], log)
    else:
        run_engine(None, engine, [job], log)
    if not os.path.exists(out_path):
        raise SystemExit('generation produced no audio file')
    return {
        'engine': engine,
        'provider_type': spec.provider_type,
        'settings': merged,
        'seed': int(seed),
        'text': say,
        'source_text': text,
        'phonemes': phonemes or None,
        'emphasis': emphasis or {},
        'by': by,
        'created': time.strftime('%Y-%m-%dT%H:%M:%S'),
        **measure(out_path),
    }
