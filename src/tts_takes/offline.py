"""Engine processes run without internet.

A speech engine runs its own Python packages (torch, transformers, onnxruntime, ...) with your rights. If one of those
were ever compromised, it could read your files; what it cannot do here is send them anywhere. Every program tts-takes
runs in an engine's environment (the long-lived engine process and `tts-takes doctor`'s checks) starts in a box
without network:

- macOS: the system's sandbox (`sandbox-exec`). No connection over the internet or to programs on this computer (no
  ports, no DNS), only to the engine's own socket in the private run folder. It cannot ask the system to open an app
  or a web address for it, or to start a program outside the box.
- Linux: a seccomp filter the kernel enforces: the process cannot make any new socket at all (it answers on one made
  before the filter, in the private run folder), cannot set up io_uring, and cannot trace or write into other programs.
  The filter is in place before any of the environment's packages is imported (`-S`, then `site`).
- Windows: no box yet; `tts-takes doctor` says so.

What the box does not do: limit which files the engine reads or writes (it needs your voice clips and its models).
Models are downloaded by tts-takes itself (models.py), so engines need no internet. An engine whose description says
`[runtime] network = true` (one you added yourself that needs it) runs without the box, and `tts-takes doctor` says so;
so does every engine if you set TTS_TAKES_ENGINE_INTERNET=1 on your computer.
"""

import json
import os
import platform
import struct
import sys

ALLOW_ENV = 'TTS_TAKES_ENGINE_INTERNET'

MACOS_PROFILE = """
(version 1)
(allow default)
(deny network*)
(allow network-bind network-inbound (local unix-socket (subpath (param "RUN"))))
(allow network-outbound (remote unix-socket (subpath (param "RUN"))))
(deny mach-lookup
  (global-name-regex #"^com\\.apple\\.coreservices\\.")
  (global-name-regex #"^com\\.apple\\.lsd\\.")
  (global-name "com.apple.nsurlsessiond")
  (global-name "com.apple.pasteboard.1"))
"""

# Linux system calls by number, x86-64 and arm64: (AUDIT_ARCH, socket, io_uring_setup, ptrace, process_vm_readv,
# process_vm_writev)
_LINUX_CALLS = {
    'x86_64': (0xC000003E, 41, 425, 101, 310, 311),
    'aarch64': (0xC00000B7, 198, 425, 117, 270, 271),
}
_LINUX_CALLS['amd64'] = _LINUX_CALLS['x86_64']
_LINUX_CALLS['arm64'] = _LINUX_CALLS['aarch64']

# classic BPF, as seccomp runs it
BPF_LD_ABS, BPF_JEQ, BPF_JGE, BPF_RET = 0x20, 0x15, 0x35, 0x06
SECCOMP_ALLOW, SECCOMP_EPERM = 0x7FFF0000, 0x00050000 | 1


def linux_filter(machine):
    """The seccomp program (bytes of struct sock_filter) for this processor: a system call of another ABI (32-bit, x32)
    fails, and so do socket(), io_uring_setup(), ptrace() and process_vm_readv/writev(); everything else is allowed."""
    audit, *denied = _LINUX_CALLS[machine]

    def op(code, k, jt=0, jf=0):
        return struct.pack('=HBBI', code, jt, jf, k)

    n = len(denied)
    prog = [op(BPF_LD_ABS, 4), op(BPF_JEQ, audit, 1, 0), op(BPF_RET, SECCOMP_EPERM), op(BPF_LD_ABS, 0)]
    prog.append(op(BPF_JGE, 0x40000000, n + 1, 0))  # x32 system calls on x86-64
    prog += [op(BPF_JEQ, nr, n - i, 0) for i, nr in enumerate(denied)]
    prog += [op(BPF_RET, SECCOMP_ALLOW), op(BPF_RET, SECCOMP_EPERM)]
    return b''.join(prog)


# Runs first in the engine's Python, started with -S (no site-packages yet, so none of its packages has run): makes the
# engine's listening socket if it serves one, installs the filter (argv[2], hex), checks it holds, then loads
# site-packages and runs what was asked (argv[1], the command line it stands for, as JSON).
LINUX_BOOT = r"""
import ctypes, json, os, socket, sys
args = json.loads(sys.argv[1])
code = bytes.fromhex(sys.argv[2])
if args[:3] == ['-m', 'tts_takes_engine', 'serve']:
    path = args[3]
    if os.path.exists(path):
        os.unlink(path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        srv.bind(path)
    finally:
        os.umask(old)
    srv.listen(16)
    args = args + ['--fd', str(srv.detach())]
class Fprog(ctypes.Structure):
    _fields_ = [('len', ctypes.c_ushort), ('filter', ctypes.c_void_p)]
buf = ctypes.create_string_buffer(code, len(code))
fprog = Fprog(len(code) // 8, ctypes.cast(buf, ctypes.c_void_p))
libc = ctypes.CDLL(None, use_errno=True)
libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
if libc.prctl(38, 1, None, 0, 0) or libc.prctl(22, 2, ctypes.addressof(fprog), 0, 0):
    sys.exit('tts-takes: could not close the network for this engine (%s); set TTS_TAKES_ENGINE_INTERNET=1 to run '
             'engines without the box' % os.strerror(ctypes.get_errno()))
try:
    socket.socket(socket.AF_INET, socket.SOCK_STREAM).close()
except PermissionError:
    pass
else:
    sys.exit('tts-takes: the network box did not hold; not starting the engine')
import site
site.main()
if args[0] == '-m':
    import runpy
    sys.argv = [args[1]] + args[2:]
    runpy.run_module(args[1], run_name='__main__', alter_sys=True)
else:
    sys.argv = ['-c'] + args[2:]
    exec(compile(args[1], '<string>', 'exec'), {'__name__': '__main__', '__builtins__': __builtins__})
"""


def wanted(spec=None):
    """Whether an engine should run in the box: always, unless its description says `[runtime] network = true` or
    TTS_TAKES_ENGINE_INTERNET=1 is set on this computer."""
    if os.environ.get(ALLOW_ENV) == '1':
        return False
    runtime = getattr(spec, 'runtime', None) or {}
    return runtime.get('network') is not True


def box():
    """('macos' | 'linux', None) where engines can be boxed here, else (None, why not)."""
    if sys.platform == 'darwin':
        if os.path.exists('/usr/bin/sandbox-exec'):
            return 'macos', None
        return None, 'macOS without /usr/bin/sandbox-exec'
    if sys.platform.startswith('linux'):
        if platform.machine() not in _LINUX_CALLS:
            return None, f'Linux on {platform.machine()} (the box knows x86-64 and arm64)'
        return 'linux', None
    return None, f'{platform.system() or sys.platform} has no network box for engines yet'


def status(spec=None):
    """(True, how) if this engine runs without internet here, else (False, why it has internet)."""
    if os.environ.get(ALLOW_ENV) == '1':
        return False, f'{ALLOW_ENV}=1 is set on this computer'
    if not wanted(spec):
        return False, 'its description asks for internet ([runtime] network = true)'
    kind, why = box()
    if not kind:
        return False, why
    return True, 'macOS sandbox' if kind == 'macos' else 'Linux seccomp filter'


def command(cmd, spec=None, run_dir=None):
    """`cmd` (`[python, '-m' | '-c', ...]` in an engine's environment) as it starts without network: wrapped in the
    box where there is one and the engine should have it, unchanged otherwise. `run_dir`: the private folder whose
    sockets the engine may use (macOS; on Linux the socket is made before the box closes)."""
    if not wanted(spec):
        return list(cmd)
    kind, _ = box()
    if kind == 'macos':
        if run_dir is None:
            from .engine_client import run_dir as private

            run_dir = private()
        return ['/usr/bin/sandbox-exec', '-p', MACOS_PROFILE, '-D', f'RUN={os.path.realpath(run_dir)}', *cmd]
    if kind == 'linux':
        python, args = cmd[0], list(cmd[1:])
        if not args or args[0] not in ('-m', '-c'):
            raise ValueError(f'cannot box {cmd!r}')
        return [python, '-S', '-c', LINUX_BOOT, json.dumps(args), linux_filter(platform.machine()).hex()]
    return list(cmd)


def env(environ):
    """Environment for a boxed engine: libraries that would try the internet are told it is not there, so they read
    what is on disk instead of waiting for a connection that cannot come."""
    quiet = ('HF_HUB_OFFLINE', 'TRANSFORMERS_OFFLINE', 'HF_DATASETS_OFFLINE', 'HF_HUB_DISABLE_TELEMETRY')
    return {**environ, **dict.fromkeys(quiet, '1')}


def self_test(python=None):
    """(True, how) if a boxed Python here can neither reach this computer's ports nor make a socket for the internet;
    (False, what went wrong) otherwise. For `tts-takes doctor`."""
    import socket
    import subprocess
    import tempfile

    kind, why = box()
    if not kind:
        return False, why
    probe = (
        'import socket, sys\n'
        'try:\n'
        '    socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=3).close()\n'
        'except OSError as e:\n'
        '    print("blocked", type(e).__name__)\n'
        'else:\n'
        '    print("open")\n'
    )
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(('127.0.0.1', 0))
    srv.listen(1)
    try:
        with tempfile.TemporaryDirectory() as d:
            cmd = command([python or sys.executable, '-c', probe, str(srv.getsockname()[1])], run_dir=d)
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=d, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f'the box did not start ({e})'
    finally:
        srv.close()
    out = (r.stdout or '').strip()
    if r.returncode == 0 and out.startswith('blocked'):
        return True, 'macOS sandbox' if kind == 'macos' else 'Linux seccomp filter'
    if r.returncode == 0:
        return False, 'a boxed program could still connect'
    last = (r.stderr or '').strip().splitlines()[-1:]
    return False, last[0] if last else f'exit code {r.returncode}'
