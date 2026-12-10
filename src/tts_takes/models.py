"""Model files an engine's description lists as plain downloads ([[models.files]] with a url or the models' base_url):
one place that says what is missing, asks before downloading (naming size, source and licence) and checks every file
against its SHA-256. Engines that take their models from Hugging Face (`hf_repo`) download them in their own process,
asking the same way.
"""

import hashlib
import os
import sys
import urllib.request


def _url(spec, f):
    return f.get('url') or (spec.models.get('base_url', '') + f['file'])


def missing(spec, options=None):
    """[{file, size, sha256, ...}] of the plain model files that are not in the engine's model folder yet."""
    d = spec.model_dir(options)
    return [f for f in spec.model_files() if d and not os.path.exists(os.path.join(d, f['file']))]


def ensure(spec, options, ask, log=print):
    """Download whatever is missing, after asking. Raises SystemExit if declined or if a download does not match."""
    need = missing(spec, options)
    if not need:
        return False
    d = spec.model_dir(options)
    question = (
        f'{spec.title} needs its model files, which are not in {d} yet:\n'
        + ''.join(f'  {f["file"]} ({f.get("size", "?")}) from {_url(spec, f)}\n' for f in need)
        + f'Licence: {spec.models.get("license") or spec.data.get("license") or "see the source"}. Download?'
    )
    if not ask(question):
        raise SystemExit(f'{spec.name}: model files missing; nothing downloaded.')
    os.makedirs(d, exist_ok=True)
    for f in need:
        log(f'downloading {f["file"]} ({f.get("size", "?")})')
        dst = os.path.join(d, f['file'])
        tmp = dst + '.part'
        h = hashlib.sha256()
        try:
            with urllib.request.urlopen(_url(spec, f)) as r, open(tmp, 'wb') as out:
                total, done, shown = int(r.headers.get('Content-Length') or 0), 0, -1
                for chunk in iter(lambda: r.read(1 << 20), b''):
                    h.update(chunk)
                    out.write(chunk)
                    done += len(chunk)
                    pct = 100 * done // total if total else -1
                    if pct >= 0 and pct // 10 != shown // 10 and sys.stderr.isatty():
                        sys.stderr.write(f'\r  {pct}% of {total / 1e6:.0f} MB')
                        sys.stderr.flush()
                        shown = pct
            if shown >= 0:
                sys.stderr.write('\n')
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        if f.get('sha256') and h.hexdigest() != f['sha256']:
            os.remove(tmp)
            raise SystemExit(f'{f["file"]}: checksum does not match the known file; deleted it.')
        os.replace(tmp, dst)
    return True
