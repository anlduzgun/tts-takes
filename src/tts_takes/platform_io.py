"""Filesystem operations shared by the studio, CLI and MCP processes."""

import contextlib
import errno
import os
import time


def relative_path(path, start):
    """Paths on a different Windows drive cannot be expressed relative to the project."""
    try:
        return os.path.relpath(path, start)
    except ValueError:
        return os.path.abspath(path)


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
