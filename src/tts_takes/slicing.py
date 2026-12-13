"""Cut a short WAV out of a take or a notebook output, so an agent that cannot hear can hand the moment a note is about
to an audio-capable model or tool.

Slices are plain derived files under `<project.out>/.slices/` (safe to delete; made again on request):

    .slices/<target>_<start ms>-<end ms>.wav   the range asked for, with `pad_s` of context on each side (PCM 16-bit)
"""

import math
import os
import re

import soundfile as sf

EPS = 1e-6
MAX_PAD_S = 5.0
DEFAULT_PAD_S = 0.3
SLICES = '.slices'
_UNSAFE = re.compile(r'[^A-Za-z0-9_.-]+')


def _seconds(v, what):
    if isinstance(v, bool):
        raise SystemExit(f'{what} must be a number of seconds')
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise SystemExit(f'{what} must be a number of seconds')
    if not math.isfinite(x):
        raise SystemExit(f'{what} must be a finite number of seconds')
    return x


def slice_name(target, start_s, end_s):
    """A deterministic, safe file name for a slice of `target` (e.g. "03-kokoro-adam~2" or "nb-x-c_1-out_2")."""
    slug = _UNSAFE.sub('-', str(target or 'audio')).strip('-.') or 'audio'
    return f'{slug[:120]}_{int(round(start_s * 1000))}-{int(round(end_s * 1000))}.wav'


def slice_wav(src_wav, dest_wav, start_s, end_s, pad_s=DEFAULT_PAD_S, slices_dir=None):
    """Write `[start_s - pad_s, end_s + pad_s]` of `src_wav` (clamped to the recording) to `dest_wav` as 16-bit PCM.

    `dest_wav` must lie inside `slices_dir` (the project's `<out>/.slices`); `rel_path` is relative to the folder that
    holds `slices_dir` (the project's output folder). Returns {path, rel_path, clip_start_s, clip_end_s, focus_start_s,
    focus_end_s, dur, sample_rate}: clip_* is where the slice sits in the original recording, focus_* where the range
    asked for sits inside the slice, dur the slice's length."""
    if not slices_dir:
        raise SystemExit('slices_dir is required')
    start_s, end_s = _seconds(start_s, 'start_s'), _seconds(end_s, 'end_s')
    pad_s = DEFAULT_PAD_S if pad_s is None else _seconds(pad_s, 'pad_s')
    if pad_s < 0:
        raise SystemExit('pad_s cannot be negative')
    pad_s = min(pad_s, MAX_PAD_S)

    root = os.path.realpath(slices_dir)
    dest = os.path.realpath(dest_wav)
    if not dest.startswith(root + os.sep) or not dest.lower().endswith('.wav'):
        raise SystemExit("a slice can only be written as a .wav inside the project's .slices folder")
    if not os.path.isfile(src_wav):
        raise SystemExit(f'audio file not found: {src_wav}')
    try:
        info = sf.info(src_wav)
    except Exception as e:
        raise SystemExit(f'cannot read audio {src_wav}: {e}')
    sr = int(info.samplerate)
    dur = info.frames / sr if sr else 0.0
    if not (0 <= start_s < end_s <= dur + EPS):
        raise SystemExit(f'choose 0 <= start_s < end_s <= {dur:.3f} (the recording is {dur:.3f} s long)')
    end_s = min(end_s, dur)
    clip_start, clip_end = max(0.0, start_s - pad_s), min(dur, end_s + pad_s)
    a, b = int(round(clip_start * sr)), min(info.frames, int(round(clip_end * sr)))
    if b <= a:
        raise SystemExit('the range is too short to slice')
    x, _ = sf.read(src_wav, start=a, stop=b, dtype='float32', always_2d=True)

    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + '.tmp'
    sf.write(tmp, x, sr, subtype='PCM_16', format='WAV')
    os.replace(tmp, dest)
    clip_start, clip_end = a / sr, b / sr
    return {
        'path': dest,
        'rel_path': os.path.relpath(dest, os.path.dirname(root)).replace(os.sep, '/'),
        'clip_start_s': round(clip_start, 3),
        'clip_end_s': round(clip_end, 3),
        'focus_start_s': round(start_s - clip_start, 3),
        'focus_end_s': round(end_s - clip_start, 3),
        'dur': round((b - a) / sr, 3),
        'sample_rate': sr,
    }


def slice_project_audio(project, rel_wav, target, start_s, end_s, pad_s=DEFAULT_PAD_S):
    """Slice a recording of `project` given by its path relative to the output folder (`audio/03/k.wav`); refuses
    paths that lead outside the output folder."""
    out = os.path.realpath(project.out)
    src = os.path.realpath(project.file(rel_wav))
    if not src.startswith(out + os.sep):
        raise SystemExit("that recording is outside the project's output folder")
    s, e = _seconds(start_s, 'start_s'), _seconds(end_s, 'end_s')
    slices = project.file(SLICES)
    return slice_wav(src, os.path.join(slices, slice_name(target, s, e)), s, e, pad_s, slices_dir=slices)
