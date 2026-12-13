"""Safe localhost audio Range streaming, reference voice uploads, folder browsing, and Finder reveal."""

import mimetypes
import os
import re
import subprocess
import sys
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from .. import projects
from ..project import Project
from .engine_ops import auditions_dir

router = APIRouter()

SAFE_AUDIO_EXT = {'.wav', '.mp3', '.m4a', '.flac', '.ogg'}


def _stream_file_range(path: str, request: Request) -> Response:
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail='audio file not found')
    size = os.path.getsize(path)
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
        'Accept-Ranges': 'bytes',
        'Cache-Control': 'no-store',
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


@router.get('/api/projects/{pid}/audio/{rel_path:path}')
def stream_project_audio(pid: str, rel_path: str, request: Request):
    p = _load_project(pid)
    if rel_path.startswith('refs/'):
        full = _safe_under(p.root, rel_path)
    elif rel_path.startswith('out-refs/'):
        full = _safe_under(p.out, 'refs/' + rel_path[len('out-refs/') :])
    else:
        full = _safe_under(p.out, rel_path)
    return _stream_file_range(full, request)


@router.get('/api/auditions/{filename}')
def stream_audition(filename: str, request: Request):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+\.wav', filename):
        raise HTTPException(status_code=400, detail='invalid filename')
    full = _safe_under(auditions_dir(), filename)
    return _stream_file_range(full, request)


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
    data = await file.read()
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail='reference clip exceeds 50 MB limit')
    with open(dst, 'wb') as f:
        f.write(data)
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
    if sys.platform == 'darwin':
        cmd = ['open', target] if os.path.isdir(target) else ['open', '-R', target]
        subprocess.Popen(cmd)
        return {'ok': True}
    return {'ok': False, 'message': 'Reveal in Finder is supported on macOS.'}
