"""Model files: every download an engine needs happens here, in tts-takes, never in the engine's own process (which
has no internet; see offline.py).

Plain downloads ([[models.files]] with a url or the models' base_url): one place that says what is missing, asks before
downloading (naming size, source and licence) and checks every file against its SHA-256.

Hugging Face models (`hf_repo`): only a revision the description pins (a commit), every file checked against the hash
Hugging Face lists for that commit (SHA-256 for large files, the git object hash for the others), plus the description's
own SHA-256 where it has them. Model Hub downloads one before the engine starts; an engine that needs another while it
runs asks for it (tts_takes_engine.fetch), and `fetch_for_engine` downloads it after asking, if its description pins it.

`download_file` is the one download loop the terminal, the page and those requests use.
"""

import fnmatch
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
from contextlib import suppress

CHUNK = 1 << 20  # bytes read at a time; a cancelled download stops within one chunk


class DownloadCancelled(Exception):
    """A download stopped because it was cancelled; its partial file is deleted. (The page's job manager treats it as
    a cancelled job, like its own JobCancelled.)"""


def _url(spec, f):
    return f.get('url') or (spec.models.get('base_url', '') + f['file'])


def download_file(url, dst, sha256=None, on_progress=None, cancel_event=None, git_blob=None, headers=None):
    """Download to a private temporary file next to `dst`. Replace it only once complete and checked.

    `on_progress(done, total)` is called as bytes arrive (total 0 when the server does not say); `cancel_event` (a
    threading.Event) is looked at before every chunk: once set, the partial file is deleted and DownloadCancelled
    raised. A file that does not match `sha256`, or `git_blob` ((git object id, size), the hash git and Hugging Face
    give a small file), is deleted (SystemExit). `headers` go to `url`'s host only, never on to where it redirects.
    Returns the number of bytes downloaded."""
    tmp = None
    h = hashlib.sha256()
    g = None
    if git_blob:
        g = hashlib.sha1(b'blob %d\0' % git_blob[1], usedforsecurity=False)
    done = 0
    req = urllib.request.Request(url, headers={'User-Agent': 'tts-takes'})
    for k, v in (headers or {}).items():
        req.add_unredirected_header(k, v)
    try:
        with (
            urllib.request.urlopen(req, timeout=60) as r,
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
                if g is not None:
                    g.update(chunk)
                out.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
        if not done or (total and done != total):
            raise SystemExit(f'{os.path.basename(dst)}: incomplete download ({done} bytes).')
        if (sha256 and h.hexdigest() != sha256) or (g is not None and g.hexdigest() != git_blob[0]):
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


# --- Hugging Face ---------------------------------------------------------------------------------------------------


def hf_endpoint():
    """Hugging Face's address: $HF_ENDPOINT (a mirror) if set, as huggingface_hub reads it."""
    return (os.environ.get('HF_ENDPOINT') or 'https://huggingface.co').rstrip('/')


def _hf_auth():
    """The Hugging Face token of this computer, for gated models: $HF_TOKEN, else huggingface_hub's token file."""
    token = os.environ.get('HF_TOKEN') or os.environ.get('HUGGING_FACE_HUB_TOKEN')
    if not token:
        home = os.environ.get('HF_HOME') or os.path.join(os.environ.get('XDG_CACHE_HOME') or '~/.cache', 'huggingface')
        path = os.environ.get('HF_TOKEN_PATH') or os.path.join(home, 'token')
        with suppress(OSError):
            with open(os.path.expanduser(path), encoding='utf-8') as f:
                token = f.read().strip()
    return {'Authorization': f'Bearer {token}'} if token else {}


def hf_allow_patterns(spec):
    """Which files of a Hugging Face model to download: the description's `allow_patterns`; with a pinned revision,
    exactly the files it lists; otherwise None (the whole snapshot)."""
    m = spec.models
    if m.get('allow_patterns'):
        return list(m['allow_patterns'])
    if m.get('revision') and m.get('files') and not m.get('full_snapshot'):
        return list(m['files'])
    return None


def hf_revision(spec, repo):
    """The commit the description pins for `repo` (its `hf_repo` or one in [models.revisions]), or None."""
    m = spec.models
    rev = (m.get('revisions') or {}).get(repo) or (m.get('revision') if repo == m.get('hf_repo') else None)
    return rev if rev and re.fullmatch(r'[0-9a-f]{40}', rev) else None


def hf_listing(repo, revision):
    """[{path, size, sha256 or None, git}] of every file of `repo` at commit `revision`, as Hugging Face lists them."""
    if not re.fullmatch(r'[0-9a-f]{40}', revision or ''):
        raise SystemExit(f'{repo}: only a pinned commit is downloaded, not "{revision}"')
    url = f'{hf_endpoint()}/api/models/{urllib.parse.quote(repo)}/revision/{revision}?blobs=true'
    req = urllib.request.Request(url, headers={'User-Agent': 'tts-takes', 'Accept': 'application/json'})
    for k, v in _hf_auth().items():
        req.add_unredirected_header(k, v)
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    if data.get('sha') != revision:
        raise SystemExit(f'{repo}: Hugging Face answered for commit {data.get("sha")}, not {revision}; nothing downloaded')
    files = []
    for s in data.get('siblings') or []:
        path, lfs = s.get('rfilename') or '', s.get('lfs') or {}
        parts = path.split('/')
        if not path or path.startswith('/') or '\\' in path or any(p in ('', '.', '..') for p in parts):
            raise SystemExit(f'{repo}: refusing a file named "{path}"')
        if not lfs.get('sha256') and not s.get('blobId'):
            raise SystemExit(f'{repo}: Hugging Face lists no hash for {path}; nothing downloaded')
        size = lfs.get('size', s.get('size'))
        files.append({'path': path, 'size': int(size or 0), 'sha256': lfs.get('sha256'), 'git': s.get('blobId')})
    return files


STAGE = '.tts-takes-download'  # where a model's files wait until all of them are there


def hf_download(repo, revision, dest, allow=None, on_progress=None, cancel_event=None, log=None):
    """Download `repo` at commit `revision` into `dest` (only the files matching `allow`, all without it), each checked
    against the hash Hugging Face lists for that commit. Files arrive in a hidden folder inside `dest` and move into
    place only once every one is there and checked, so a stopped download never looks like a whole model (an
    unfinished one goes on where it stopped next time; a cancelled one is removed). Files already in place with the
    right size and hash are kept. `on_progress(done, total)` counts bytes over all files. Returns the number of files
    downloaded."""
    files = [f for f in hf_listing(repo, revision) if allow is None or any(fnmatch.fnmatch(f['path'], p) for p in allow)]
    if allow is not None:
        missing = [p for p in allow if not any(ch in p for ch in '*?[') and not any(f['path'] == p for f in files)]
        if missing:
            raise SystemExit(f'{repo}: {", ".join(missing)} is not in commit {revision}')
    total, done, fetched = sum(f['size'] for f in files), 0, 0
    auth = _hf_auth()
    base = os.path.realpath(dest)
    stage = os.path.join(base, STAGE)
    moves = []
    try:
        for f in files:
            final, staged = (os.path.join(root, *f['path'].split('/')) for root in (base, stage))
            for p in (final, staged):
                if os.path.commonpath([base, os.path.realpath(p)]) != base:
                    raise SystemExit(f'{repo}: refusing to write {f["path"]} outside {dest}')
            if _has(final, f):
                done += f['size']
                continue
            moves.append((staged, final))
            if _has(staged, f):
                done += f['size']
                continue
            os.makedirs(os.path.dirname(staged), exist_ok=True)
            if log:
                log(f'downloading {f["path"]} ({f["size"] / 1e6:.1f} MB)')

            def report(n, _total, start=done):
                if on_progress:
                    on_progress(start + n, total)

            url = f'{hf_endpoint()}/{repo}/resolve/{revision}/{urllib.parse.quote(f["path"])}'
            git = None if f['sha256'] else (f['git'], f['size'])
            download_file(url, staged, f['sha256'], on_progress=report, cancel_event=cancel_event, git_blob=git, headers=auth)
            done += f['size']
            fetched += 1
    except DownloadCancelled:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    for staged, final in moves:
        os.makedirs(os.path.dirname(final), exist_ok=True)
        os.replace(staged, final)
    shutil.rmtree(stage, ignore_errors=True)
    if on_progress:
        on_progress(total, total)
    return fetched


def _has(path, f):
    """Whether `path` already holds the file Hugging Face lists as `f` (same size and hash)."""
    try:
        if os.path.getsize(path) != f['size']:
            return False
        h = hashlib.sha256() if f['sha256'] else hashlib.sha1(b'blob %d\0' % f['size'], usedforsecurity=False)
        with open(path, 'rb') as fh:
            for chunk in iter(lambda: fh.read(CHUNK), b''):
                h.update(chunk)
    except OSError:
        return False
    return h.hexdigest() == (f['sha256'] or f['git'])


def fetch_for_engine(spec, repo, ask, log, options=None):
    """An engine process asked for Hugging Face model `repo` (tts_takes_engine.fetch): download it into its folder
    after asking, if the engine's description pins it, and return that folder. Raises SystemExit otherwise."""
    rev = hf_revision(spec, repo)
    if not rev:
        raise SystemExit(f'{spec.title} asked for {repo}, which its description does not pin; nothing downloaded.')
    dest = spec.explicit_model_dir(options) or spec.hf_local_dir(repo)
    m = spec.models
    main = repo == m.get('hf_repo')
    size = f' ({m["size"]})' if main and m.get('size') else ''
    licence = m.get('license') or spec.data.get('license') or 'see the model card'
    question = (
        f'{spec.title} needs the model {repo}{size} from {hf_endpoint()}/{repo} (licence: {licence}). '
        f'It goes into {dest}. Download?'
    )
    if not ask(question):
        raise SystemExit(
            f'{spec.title}: {repo} is not downloaded; nothing downloaded. '
            'Download it in Model Hub (Download & Install), or answer yes when asked.'
        )
    os.makedirs(dest, exist_ok=True)
    hf_download(repo, rev, dest, hf_allow_patterns(spec) if main else None, log=log)
    if main and m.get('sha256'):
        from tts_takes_engine.integrity import verify_snapshot

        verify_snapshot(dest, m)
    return dest
