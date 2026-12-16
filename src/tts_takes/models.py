"""Model files an engine's description lists as plain downloads ([[models.files]] with a url or the models' base_url):
one place that says what is missing, asks before downloading (naming size, source and licence) and checks every file
against its SHA-256. Engines that take their models from Hugging Face (`hf_repo`) download them in their own process,
asking the same way (the page's Download & Install runs `snapshot_download` into the central store instead; see
api/engine_ops.py). `download_file` is the one download loop both the terminal and the page use.
"""

import hashlib
import os
import sys
import tempfile
import urllib.request
from contextlib import suppress

CHUNK = 1 << 20  # bytes read at a time; a cancelled download stops within one chunk


class DownloadCancelled(Exception):
    """A download stopped because it was cancelled; its partial file is deleted. (The page's job manager treats it as
    a cancelled job, like its own JobCancelled.)"""


def _url(spec, f):
    return f.get('url') or (spec.models.get('base_url', '') + f['file'])


def download_file(url, dst, sha256=None, on_progress=None, cancel_event=None):
    """Download to a private temporary file next to `dst`. Replace it only once complete and checked.

    `on_progress(done, total)` is called as bytes arrive (total 0 when the server does not say); `cancel_event` (a
    threading.Event) is looked at before every chunk: once set, the partial file is deleted and DownloadCancelled
    raised. A file that does not match `sha256` is deleted (SystemExit). Returns the number of bytes downloaded."""
    tmp = None
    h = hashlib.sha256()
    done = 0
    try:
        with (
            urllib.request.urlopen(url, timeout=60) as r,
            tempfile.NamedTemporaryFile(
                dir=os.path.dirname(dst), prefix=os.path.basename(dst) + '.', suffix='.part', delete=False
            ) as out,
        ):
            tmp = out.name
            total = int(r.headers.get('Content-Length') or 0)
            if on_progress:
                on_progress(0, total)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled(f'{os.path.basename(dst)}: download cancelled')
                chunk = r.read(CHUNK)
                if not chunk:
                    break
                h.update(chunk)
                out.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
        if not done or (total and done != total):
            raise SystemExit(f'{os.path.basename(dst)}: incomplete download ({done} bytes).')
        if sha256 and h.hexdigest() != sha256:
            raise SystemExit(f'{os.path.basename(dst)}: checksum does not match the known file; deleted it.')
        os.replace(tmp, dst)
        tmp = None
        return done
    finally:
        if tmp is not None:
            with suppress(FileNotFoundError):
                os.remove(tmp)


def missing(spec, options=None):
    """[{file, size, sha256, ...}] of the plain model files still to download: none if the engine's model folder (the
    central store or an earlier download in the legacy folder; see EngineSpec.model_dir) has them all, else those not
    yet in the folder downloads go to (EngineSpec.download_dir)."""
    files = spec.model_files()
    if not files or spec.weights_in(spec.model_dir(options)):
        return []
    d = spec.download_dir(options)
    return [f for f in files if not os.path.exists(os.path.join(d, f['file']))]


def ensure(spec, options, ask, log=print):
    """Download whatever is missing, after asking. Raises SystemExit if declined or if a download does not match."""
    need = missing(spec, options)
    if not need:
        return False
    d = spec.download_dir(options)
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
        shown = [-1]

        def tty(done, total, shown=shown):  # the percentage in a terminal, every 10%
            pct = 100 * done // total if total else -1
            if pct >= 0 and pct // 10 != shown[0] // 10 and sys.stderr.isatty():
                sys.stderr.write(f'\r  {pct}% of {total / 1e6:.0f} MB')
                sys.stderr.flush()
                shown[0] = pct

        download_file(_url(spec, f), os.path.join(d, f['file']), f.get('sha256'), on_progress=tty)
        if shown[0] >= 0:
            sys.stderr.write('\n')
    return True
