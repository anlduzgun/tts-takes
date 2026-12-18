"""Write, or check, the hash-locked package lists tts-takes installs.

    python scripts/update_locks.py              write the locks; versions already locked stay (only what changed moves)
    python scripts/update_locks.py --upgrade    move every package to the newest version its inputs allow
    python scripts/update_locks.py --upgrade-package pillow    move only these (an advisory's fix), wherever locked
    python scripts/update_locks.py --check      CI: change nothing, fail if a lock is not what its inputs give, or if
                                                it does not install from wheels alone on every platform it serves

The locks:
- docker/requirements.txt: the Studio image (pyproject.toml + docker/requirements.in, Linux, Python 3.11).
- src/tts_takes/catalog/<engine>/<[runtime] lock>: an engine's environment, from its `packages` plus what
  tts-takes-engine needs (engine/pyproject.toml) and setuptools to build it, without its `lock_excludes` (packages
  it declares but never imports, such as a demo web UI). One lock serves every platform in UNIVERSAL; a
  `[platforms.<key>.runtime]` with a lock of its own gets one resolved for that platform alone.
- scripts/requirements-ci.txt: the tools CI runs (uv, at the version docker/requirements.in pins; pip-audit).

Run it from the repository root with that uv on PATH (or in $UV): another uv version may write the files differently.
"""

import argparse
import os
import re
import shutil
import subprocess
import tempfile

import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join('src', 'tts_takes', 'catalog')
COMMAND = 'python scripts/update_locks.py'
PYTHON = '3.11'  # every catalog engine's [runtime] python, and the Studio image's
CI_TOOLS = ['pip-audit==2.10.1']

#: the platforms engines are installed on, as uv names them. Apple Silicon wheels of the MLX stack need macOS 14.
PLATFORMS = {
    'macos-arm64': ('aarch64-apple-darwin', {'MACOSX_DEPLOYMENT_TARGET': '14.0'}),
    'macos-x86_64': ('x86_64-apple-darwin', {}),
    'linux-x86_64': ('x86_64-manylinux_2_28', {}),
    'linux-aarch64': ('aarch64-manylinux_2_28', {}),  # Docker on Apple Silicon
    'windows-x86_64': ('x86_64-pc-windows-msvc', {}),
}
#: what a universal lock serves. Intel Macs are left to an `intel_mac` lock: the current wheels of onnxruntime and
#: torch are not built for them, so an engine that runs there needs older versions than everywhere else.
UNIVERSAL = ['macos-arm64', 'linux-x86_64', 'linux-aarch64', 'windows-x86_64']
#: which platforms an engine.toml `[platforms.<key>]` section stands for (specs.platform_keys)
PLATFORM_KEYS = {
    'apple_silicon': ['macos-arm64'],
    'intel_mac': ['macos-x86_64'],
    'linux': ['linux-x86_64', 'linux-aarch64'],
    'windows': ['windows-x86_64'],
}


def uv_version():
    """The uv docker/requirements.in pins: the one these files are written with."""
    with open(os.path.join(ROOT, 'docker', 'requirements.in'), encoding='utf-8') as f:
        return re.search(r'^uv==(\S+)', f.read(), re.M).group(1)


def uv():
    exe = os.environ.get('UV') or shutil.which('uv')
    if not exe:
        raise SystemExit('needs uv: pip install --require-hashes -r scripts/requirements-ci.txt')
    got = subprocess.run([exe, '--version'], capture_output=True, text=True, check=True).stdout.split()[1]
    if got != uv_version():
        raise SystemExit(f'{exe} is uv {got}; the locks are written with uv {uv_version()} (docker/requirements.in)')
    return exe


class Lock:
    """One lock file: where it is, what it is made from, which platforms install it."""

    def __init__(self, path, requirements, platforms, universal, excludes=()):
        self.path, self.requirements, self.platforms = path, list(requirements), list(platforms)
        self.universal, self.excludes = universal, list(excludes)


def engine_locks():
    """A Lock for every catalog engine lock (each platform variant its own)."""
    with open(os.path.join(ROOT, 'engine', 'pyproject.toml'), 'rb') as f:
        engine_deps = tomllib.load(f)['project']['dependencies']
    out = []
    for name in sorted(os.listdir(os.path.join(ROOT, CATALOG))):
        path = os.path.join(ROOT, CATALOG, name, 'engine.toml')
        if not os.path.isfile(path):
            continue
        with open(path, 'rb') as f:
            data = tomllib.load(f)
        rt = data.get('runtime', {})
        if rt.get('kind', 'python') != 'python' or not rt.get('lock'):
            continue
        if str(rt.get('python', PYTHON)) != PYTHON:
            raise SystemExit(f'{path}: locks are written for Python {PYTHON}')
        served, variants = set(UNIVERSAL), []
        for key, patch in sorted((data.get('platforms') or {}).items()):
            prt = (patch or {}).get('runtime') or {}
            if prt.get('lock') and prt['lock'] != rt['lock']:
                if key not in PLATFORM_KEYS:
                    raise SystemExit(f'{path}: [platforms.{key}.runtime] lock: no platform is known for "{key}"')
                served -= set(PLATFORM_KEYS[key])
                packages = prt.get('packages', rt.get('packages', []))
                excludes = prt.get('lock_excludes', rt.get('lock_excludes', []))
                variants.append((prt['lock'], packages, PLATFORM_KEYS[key], False, excludes))
        variants.insert(0, (rt['lock'], rt.get('packages', []), sorted(served), True, rt.get('lock_excludes', [])))
        for lock, packages, plats, universal, excludes in variants:
            reqs = [*packages, *engine_deps, 'setuptools>=64']  # setuptools: builds tts-takes-engine, no isolation
            out.append(Lock(os.path.join(CATALOG, name, lock), reqs, plats, universal, excludes))
    return out


def _write_lines(path, lines):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(''.join(line + '\n' for line in lines))
    return path


def pins(exe, requirements, platform, no_deps, excludes=None):
    """The name==version set uv resolves `requirements` to on one platform, from wheels alone."""
    target, env = PLATFORMS[platform]
    cmd = [exe, 'pip', 'compile', '--quiet', '--no-header', '--no-annotate', '--python-version', PYTHON,
           '--python-platform', target, '--only-binary', ':all:', requirements]  # fmt: skip
    if no_deps:
        cmd.append('--no-deps')
    if excludes:
        cmd += ['--excludes', excludes]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env={**os.environ, **env})
    if r.returncode:
        raise SystemExit(f'{requirements} does not install on {platform}:\n{r.stderr.strip()}')
    return {line.split(';')[0].strip().lower() for line in r.stdout.splitlines() if '==' in line}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--upgrade', action='store_true')
    ap.add_argument('--upgrade-package', action='append', default=[], metavar='NAME')
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    exe = uv()
    work = tempfile.mkdtemp(prefix='locks-')
    stale = []

    def write(rel, args, env=None):
        dest = os.path.join(work, rel.replace(os.sep, '__'))
        if os.path.exists(os.path.join(ROOT, rel)):
            # Its versions are kept, its hashes never: uv would carry them over, and a hash changed by hand (a file
            # swapped on the way) must show up as a difference. Every hash is read from the index again.
            with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
                _write_lines(dest, [ln.rstrip().removesuffix('\\').rstrip() for ln in f if '--hash=' not in ln])
        cmd = [exe, 'pip', 'compile', '--quiet', *args, '--custom-compile-command', COMMAND, '-o', dest]
        cmd += ['--upgrade'] if a.upgrade else [arg for name in a.upgrade_package for arg in ('--upgrade-package', name)]
        subprocess.run(cmd, cwd=ROOT, check=True, env={**os.environ, **(env or {})})
        with open(dest, 'rb') as new:
            changed = not os.path.exists(os.path.join(ROOT, rel)) or open(os.path.join(ROOT, rel), 'rb').read() != new.read()
        if changed:
            stale.append(rel)
            if not a.check:
                shutil.copyfile(dest, os.path.join(ROOT, rel))
                print(f'wrote {rel}')

    try:
        write(os.path.join('docker', 'requirements.txt'), [
            'pyproject.toml', 'docker/requirements.in', '--python-version', PYTHON, '--python-platform', 'linux',
            '--generate-hashes', '--only-binary', ':all:', '--no-emit-package', 'tts-takes-engine',
        ])  # fmt: skip
        tools = _write_lines(os.path.join(work, 'ci.in'), [f'uv=={uv_version()}', *CI_TOOLS])
        write(os.path.join('scripts', 'requirements-ci.txt'), [
            tools, '--universal', '--python-version', PYTHON, '--only-binary', ':all:', '--generate-hashes', '--no-annotate',
        ])  # fmt: skip
        for i, lock in enumerate(engine_locks()):
            src = _write_lines(os.path.join(work, f'{i}.in'), lock.requirements)
            excludes = _write_lines(os.path.join(work, f'{i}.excludes'), lock.excludes) if lock.excludes else None
            first = lock.platforms[0]
            where = ['--universal'] if lock.universal else ['--python-platform', PLATFORMS[first][0]]
            args = [src, '--python-version', PYTHON, *where, '--only-binary', ':all:', '--generate-hashes', '--no-annotate']
            write(lock.path, args + (['--excludes', excludes] if excludes else []), {} if lock.universal else PLATFORMS[first][1])
            if a.check:  # complete on every platform it serves, and every file there a wheel
                for p in lock.platforms:
                    locked, resolved = pins(exe, lock.path, p, True), pins(exe, lock.path, p, False, excludes)
                    if locked != resolved:
                        missing, extra = sorted(resolved - locked), sorted(locked - resolved)
                        raise SystemExit(f'{lock.path} is not complete on {p}: needs {missing}, names {extra}')
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if a.check and stale:
        raise SystemExit(f'not what their inputs give (run `{COMMAND}`): {", ".join(stale)}')
    print('locks checked' if a.check else 'locks up to date' if not stale else 'done')


if __name__ == '__main__':
    main()
