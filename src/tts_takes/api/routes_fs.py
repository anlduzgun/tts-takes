"""Local audio streaming, reference voice uploads, folder browsing and desktop file manager integration."""

import contextlib
import mimetypes
import os
import re
import shutil
import stat
import subprocess
import sys
from typing import Annotated

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from .. import projects
from ..project import Project
from .engine_ops import auditions_dir

router = APIRouter()

SAFE_AUDIO_EXT = {'.wav', '.mp3', '.m4a', '.flac', '.ogg'}


def _etag_matches(header: str, etag: str) -> bool:
    tags = [t.strip() for t in header.split(',')]
    return '*' in tags or any((t[2:] if t.startswith('W/') else t) == etag for t in tags)


def _stream_file_range(path: str, request: Request) -> Response:
    try:
        st = os.stat(path)
    except OSError:
        raise HTTPException(status_code=404, detail='audio file not found') from None
    if not stat.S_ISREG(st.st_mode):
        raise HTTPException(status_code=404, detail='audio file not found')
    size = st.st_size
    # A file's time and size name its content: a replayed take is answered from the browser's cache, or with a 304.
    etag = f'"{st.st_mtime_ns:x}-{size:x}"'
    cache = {'ETag': etag, 'Cache-Control': 'private, max-age=3600'}
    inm = request.headers.get('if-none-match')
    if inm and _etag_matches(inm, etag):
        return Response(status_code=304, headers=cache)
    start, end = 0, max(0, size - 1)
    rng_hdr = request.headers.get('range') or ''
    m = re.fullmatch(r'bytes=(\d*)-(\d*)', rng_hdr.strip())
    is_partial = False
    if m and size > 0:
        a, b = m.groups()
        if a:
            start = int(a)
            end = int(b) if b else size - 1
        elif b:
            start = max(0, size - int(b))
            end = size - 1
        end = min(end, size - 1)
        if start > end or start >= size:
            raise HTTPException(status_code=416, detail='requested range not satisfiable')
        is_partial = True
    with open(path, 'rb') as fh:
        fh.seek(start)
        data = fh.read(end - start + 1) if size > 0 else b''
    ctype = mimetypes.guess_type(path)[0] or 'audio/wav'
    headers = {
        **cache,
        'Accept-Ranges': 'bytes',
        'Content-Length': str(len(data)),
    }
    if is_partial:
        headers['Content-Range'] = f'bytes {start}-{end}/{size}'
    return Response(content=data, status_code=206 if is_partial else 200, media_type=ctype, headers=headers)


def _safe_under(root: str, rel: str) -> str:
    base = os.path.realpath(root)
    target = os.path.realpath(os.path.join(base, rel))
    if target != base and not target.startswith(base + os.sep):
        raise HTTPException(status_code=403, detail='invalid file path')
    return target


def _load_project(pid: str) -> Project:
    cfg = projects.find(pid)
    if not cfg or not os.path.exists(cfg):
        raise HTTPException(status_code=404, detail='project not found')
    return Project(cfg)


_audio_roots = {}  # config path -> (mtime_ns, root, out)


def _project_audio_roots(pid: str) -> tuple[str, str]:
    """A project's folder and its takes folder, read from its config alone and kept until the config changes.
    (Project() also reads the script and checks the takes: far too much for every byte range of every clip.)"""
    cfg = projects.find(pid)
    try:
        mtime = os.stat(cfg).st_mtime_ns if cfg else None
    except OSError:
        mtime = None
    if mtime is None:
        raise HTTPException(status_code=404, detail='project not found')
    cfg = os.path.abspath(cfg)
    hit = _audio_roots.get(cfg)
    if not hit or hit[0] != mtime:
        try:
            with open(cfg, 'rb') as f:
                out = tomllib.load(f).get('out', 'takes')
        except (OSError, tomllib.TOMLDecodeError):
            raise HTTPException(status_code=404, detail='project not found') from None
        root = os.path.dirname(cfg)
        # as Project.path() resolves it
        out = out if os.path.isabs(out) else os.path.normpath(os.path.join(root, os.path.expanduser(out)))
        hit = _audio_roots[cfg] = (mtime, root, out)
    return hit[1], hit[2]


@router.get('/api/projects/{pid}/audio/{rel_path:path}')
def stream_project_audio(pid: str, rel_path: str, request: Request):
    root, out = _project_audio_roots(pid)
    if rel_path.startswith('refs/'):  # inside refs/ only: never "refs/../.env" or another file of the project
        full = _safe_under(os.path.join(root, 'refs'), rel_path[len('refs/') :])
    elif rel_path.startswith('out-refs/'):
        full = _safe_under(out, 'refs/' + rel_path[len('out-refs/') :])
    else:
        full = _safe_under(out, rel_path)
    return _stream_file_range(full, request)


@router.get('/api/auditions/{filename}')
def stream_audition(filename: str, request: Request):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+\.wav', filename):
        raise HTTPException(status_code=400, detail='invalid filename')
    full = _safe_under(auditions_dir(), filename)
    return _stream_file_range(full, request)


MAX_REF_BYTES = 50 * 1024 * 1024  # a reference clip; app.py refuses a larger request before reading it


@router.post('/api/projects/{pid}/refs/upload')
async def upload_ref(pid: str, file: Annotated[UploadFile, File()]):
    p = _load_project(pid)
    orig = os.path.basename(file.filename or 'reference.wav')
    stem, ext = os.path.splitext(orig)
    ext = ext.lower()
    if ext not in SAFE_AUDIO_EXT:
        raise HTTPException(status_code=400, detail=f'unsupported audio format "{ext}" (allowed: wav, mp3, m4a, flac, ogg)')
    clean_stem = re.sub(r'[^A-Za-z0-9_.-]+', '-', stem).strip('-.') or 'ref'
    refs_dir = os.path.join(p.root, 'refs')
    os.makedirs(refs_dir, exist_ok=True)
    name = clean_stem + ext
    dst = os.path.join(refs_dir, name)
    k = 2
    while os.path.exists(dst):
        name = f'{clean_stem}-{k}{ext}'
        dst = os.path.join(refs_dir, name)
        k += 1
    size = 0
    with open(dst, 'xb') as f:  # never over a clip that appeared meanwhile
        try:
            while chunk := await file.read(1024 * 1024):  # to disk as it comes, never whole in memory
                size += len(chunk)
                if size > MAX_REF_BYTES:
                    raise HTTPException(status_code=413, detail='reference clip exceeds 50 MB limit')
                f.write(chunk)
        except BaseException:
            f.close()
            with contextlib.suppress(OSError):
                os.remove(dst)
            raise
    rel = f'refs/{name}'
    return {'ok': True, 'name': name, 'rel': rel, 'url': f'/api/projects/{pid}/audio/{rel}'}


@router.delete('/api/projects/{pid}/refs/{filename}')
def delete_ref(pid: str, filename: str):
    p = _load_project(pid)
    if '/' in filename or '\\' in filename or filename in ('.', '..'):
        raise HTTPException(status_code=400, detail='invalid filename')
    full = _safe_under(os.path.join(p.root, 'refs'), filename)
    if not os.path.isfile(full):
        raise HTTPException(status_code=404, detail='reference clip not found')
    os.remove(full)
    return {'ok': True}


@router.get('/api/fs/browse')
def browse_fs(path: str = ''):
    target = os.path.abspath(os.path.expanduser(path.strip() or '~'))
    if os.path.isfile(target):
        target = os.path.dirname(target)
    if not os.path.isdir(target):
        target = os.path.expanduser('~')
    parent = os.path.dirname(target) if target != os.path.dirname(target) else None
    dirs = []
    try:
        for entry in sorted(os.scandir(target), key=lambda e: e.name.lower()):
            if entry.name.startswith('.'):
                continue
            try:
                if entry.is_dir():
                    is_proj = os.path.isfile(os.path.join(entry.path, 'tts-takes.toml'))
                    dirs.append({'name': entry.name, 'path': entry.path, 'is_project': is_proj})
            except OSError:
                continue
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=f'cannot read directory: {e}') from None
    home_dir = os.path.expanduser('~')
    bookmarks = [
        {'label': 'Home', 'path': home_dir},
        {'label': 'Documents', 'path': os.path.join(home_dir, 'Documents')},
        {'label': 'Desktop', 'path': os.path.join(home_dir, 'Desktop')},
    ]
    bookmarks = [b for b in bookmarks if os.path.isdir(b['path'])]
    return {
        'path': target,
        'short_path': projects.short(target),
        'parent': parent,
        'is_project': os.path.isfile(os.path.join(target, 'tts-takes.toml')),
        'dirs': dirs[:250],
        'bookmarks': bookmarks,
    }


class MkdirBody(BaseModel):
    parent: str
    name: str


@router.post('/api/fs/mkdir')
def fs_mkdir(body: MkdirBody):
    parent = os.path.abspath(os.path.expanduser(body.parent))
    if not os.path.isdir(parent):
        raise HTTPException(status_code=400, detail='parent directory does not exist')
    name = body.name.strip()
    if not name or '/' in name or '\\' in name or name in ('.', '..'):
        raise HTTPException(status_code=400, detail='invalid folder name')
    dst = os.path.join(parent, name)
    os.makedirs(dst, exist_ok=True)
    return {'ok': True, 'path': dst}


class RevealBody(BaseModel):
    path: str


@router.post('/api/fs/reveal')
def fs_reveal(body: RevealBody):
    target = os.path.abspath(os.path.expanduser(body.path))
    if not os.path.exists(target):
        raise HTTPException(status_code=404, detail='path does not exist')
    folder = target if os.path.isdir(target) else os.path.dirname(target)
    if sys.platform == 'darwin':
        # `open` shows a folder, but starts a bundle (Foo.app, an installer .pkg folder, ...): a folder whose name
        # has an extension, like a file, is shown selected in its own folder instead, and so never run.
        bundle_like = os.path.splitext(target.rstrip(os.sep))[1] != ''
        cmd = ['open', target] if folder == target and not bundle_like else ['open', '-R', target]
    elif sys.platform.startswith('linux') and (os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY')):
        # Never launch an audio player or execute the selected file. Open its directory.
        if opener := shutil.which('xdg-open'):
            cmd = [opener, folder]
        elif gio := shutil.which('gio'):
            cmd = [gio, 'open', folder]
        else:
            raise HTTPException(status_code=503, detail=f'Install xdg-utils or open this folder manually: {folder}')
    else:
        raise HTTPException(status_code=503, detail=f'No desktop file manager available. Open this folder manually: {folder}')
    try:
        subprocess.run(cmd, check=True, timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise HTTPException(status_code=503, detail=f'Could not open the folder. Open it manually: {folder}') from None
    return {'ok': True}
