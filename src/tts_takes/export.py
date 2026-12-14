"""Copy the chosen take of every line to one folder and write manifest.json next to them."""

import json
import os
import shutil

import numpy as np
import soundfile as sf

from . import __version__ as VERSION
from .audio import gain_for
from .platform_io import relative_path
from .project import outdated


def export(project, dest=None, apply_gain=False, log=print):
    dest = dest or project.export_dir
    state, picks, notes = project.store.takes(), project.store.picks(), project.store.notes()
    os.makedirs(dest, exist_ok=True)
    manifest, missing, old = {}, [], []
    for l in project.lines:
        v = picks.get(l['id'])
        info = state.get(l['id'], {}).get(v) if v else None
        if not info:
            missing.append(l['id'])
            continue
        src = project.file(info['file'])
        name = l['id'] + '.wav'
        gain = gain_for(info, project.target_lufs)
        if apply_gain:
            x, sr = sf.read(src, dtype='float32')
            sf.write(os.path.join(dest, name), np.clip(x * gain, -1, 1), sr, subtype='PCM_16')
        else:
            shutil.copyfile(src, os.path.join(dest, name))
        t = info if info.get('engine') else project.takes.get(info['take'], {})
        entry = {
            'file': name,
            'dur': round(info['dur'], 2),
            'gain': 1.0 if apply_gain else gain,
            'lufs': info['lufs'],
            'peak_db': info['peak_db'],
            'text': l['text'],
            'take': v,
            'engine': t.get('engine'),
            'seed': info['seed'],
            'settings': {
                k: (os.path.basename(s) if k == 'ref' and s and not s.startswith('kokoro:') else s)
                for k, s in t.get('settings', {}).items()
            },
        }
        for k in ('phonemes', 'emphasis'):
            if info.get(k):
                entry[k] = info[k]
        if info.get('source_text') and info['source_text'] != l['text']:
            entry['spoken_text'] = info['source_text']
        if outdated(l, info):
            old.append(l['id'])
            entry['old_text'] = info.get('line_text') or info.get('source_text') or info.get('text')
        if l.get('max'):
            entry['max'] = l['max']
        if notes.get(f'{l["id"]}/{v}'):
            entry['note'] = notes[f'{l["id"]}/{v}']
        manifest[l['id']] = entry
    with open(os.path.join(dest, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(
            {
                'generator': f'tts-takes {VERSION}',
                'target_lufs': project.target_lufs,
                'gain_applied': apply_gain,
                'lines': manifest,
            },
            f,
            indent=1,
            ensure_ascii=False,
        )
    project.store.log('you', 'export', count=len(manifest), dest=relative_path(dest, project.root))
    log(f'exported {len(manifest)} of {len(project.lines)} lines to {dest}')
    if missing:
        log('no pick yet for: ' + ' '.join(missing))
    if old:
        log('picked take is of an older text of the line: ' + ' '.join(old))
    return {'dest': dest, 'count': len(manifest), 'missing': missing, 'old_text': old}
