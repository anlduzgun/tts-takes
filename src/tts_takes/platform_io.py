"""Filesystem operations shared by the studio, CLI and MCP processes."""

import contextlib
import errno
import os
import threading
import time


def relative_path(path, start):
    """Paths on a different Windows drive cannot be expressed relative to the project."""
    try:
        return os.path.relpath(path, start)
    except ValueError:
        return os.path.abspath(path)


def temp_path(path):
    """A per-process, per-thread temp sibling next to `path` so concurrent writers never clash."""
    return f'{path}.{os.getpid()}.{threading.get_ident()}.tmp'


def _retry_windows_access(fn, *args, **kwargs):
    """Retry brief Windows PermissionError spikes (antivirus, indexer, or a closing reader handle)."""
    if os.name != 'nt':
        return fn(*args, **kwargs)
    for attempt in range(25):
        try:
            return fn(*args, **kwargs)
        except PermissionError:
            if attempt == 24:
                raise
            time.sleep(0.02 * (attempt // 5 + 1))


def replace_file(src, dst):
    """Atomic file replace with brief retry on Windows transient PermissionError."""
    return _retry_windows_access(os.replace, src, dst)


def read_text(path, encoding='utf-8'):
    """Read a text file with brief retry on Windows transient PermissionError."""

    def _read():
        with open(path, encoding=encoding) as f:
            return f.read()

    return _retry_windows_access(_read)


@contextlib.contextmanager
def exclusive_lock(path):
    """Wait for an advisory project lock. Closing the handle also releases it after an exception."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'a+b') as handle:
        if os.name == 'nt':
            import msvcrt

            # Lock the first byte even in an empty lock file. LK_LOCK would give up after ten seconds.
            handle.seek(0)
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    time.sleep(0.05)
            try:
                yield
            finally:
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
