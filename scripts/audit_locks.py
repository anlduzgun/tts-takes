"""Look for known vulnerabilities in every lock tts-takes installs: the Studio image, and each engine on each platform
it serves (so a package only Windows or an Intel Mac gets is not missed), with pip-audit.

    python scripts/audit_locks.py

An advisory fails the run unless scripts/accepted-advisories.toml accepts it for that package at that version, with a
reason, until its review date. A new version of the package, a new advisory, or a passed review date fails it again
until someone has looked. Needs the tools of scripts/requirements-ci.txt (uv, pip-audit).
"""

import collections
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile

import tomllib
import update_locks as u

ACCEPTED = os.path.join(u.ROOT, 'scripts', 'accepted-advisories.toml')


def installed_sets(exe):
    """{(lock path, platform): {'name==version', ...}}: what each lock puts on each platform it serves."""
    sets = {}
    for platform in ('linux-x86_64', 'linux-aarch64'):
        sets['docker/requirements.txt', platform] = u.pins(exe, 'docker/requirements.txt', platform, no_deps=True)
    for lock in u.engine_locks():
        for platform in lock.platforms:
            sets[lock.path, platform] = u.pins(exe, lock.path, platform, no_deps=True)
    return sets


def audit(pins):
    """pip-audit's findings for these exact versions: {(name, version): [vuln, ...]}."""
    by_name = collections.defaultdict(set)
    for pin in pins:
        name, version = pin.split('==')
        by_name[name].add(version)
    tool = [shutil.which('pip-audit')] if shutil.which('pip-audit') else [sys.executable, '-m', 'pip_audit']
    work = tempfile.mkdtemp(prefix='audit-')
    found = {}
    try:
        rounds = max(len(v) for v in by_name.values())
        for i in range(rounds):  # pip-audit takes one version of a package per file
            req = os.path.join(work, f'{i}.txt')
            with open(req, 'w', encoding='utf-8') as f:
                f.writelines(f'{n}=={sorted(vs)[i]}\n' for n, vs in sorted(by_name.items()) if i < len(vs))
            out = os.path.join(work, f'{i}.json')
            cmd = [*tool, '--disable-pip', '--no-deps', '--progress-spinner', 'off', '-r', req, '-f', 'json', '-o', out]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if not os.path.exists(out):
                raise SystemExit(f'pip-audit failed:\n{r.stderr.strip()}')
            with open(out, encoding='utf-8') as f:
                for dep in json.load(f)['dependencies']:
                    if dep.get('vulns'):
                        found[dep['name'].lower(), dep['version']] = dep['vulns']
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return found


def main():
    exe = u.uv()
    with open(ACCEPTED, 'rb') as f:
        accepted = tomllib.load(f).get('accepted', [])
    today = datetime.date.today()
    sets = installed_sets(exe)
    where = collections.defaultdict(set)
    for (lock, platform), pins in sets.items():
        for pin in pins:
            where[pin].add(f'{os.path.basename(os.path.dirname(lock))}/{os.path.basename(lock)} on {platform}')
    found = audit(where)
    failed, used = 0, set()
    for (name, version), vulns in sorted(found.items()):
        for v in {v['id']: v for v in vulns}.values():
            ids = {v['id'], *v.get('aliases', [])}
            ok = None
            for i, a in enumerate(accepted):
                if a['package'].lower() == name and a['version'] == version and ids & set(a['ids']):
                    ok = i
                    used.add(i)
            fix = ', '.join(v.get('fix_versions') or []) or 'none yet'
            places = sorted(where[f'{name}=={version}'])
            place = '; '.join(places[:3]) + (f' and {len(places) - 3} more' if len(places) > 3 else '')
            if ok is not None and accepted[ok]['review_by'] >= today:
                print(f'accepted  {name} {version} {v["id"]} (fixed in: {fix}) until {accepted[ok]["review_by"]}')
            else:
                failed += 1
                why = 'its acceptance passed its review date' if ok is not None else 'new'
                print(f'FAILED    {name} {version} {v["id"]} (fixed in: {fix}): {why}\n          in {place}')
    for i, a in enumerate(accepted):
        if i not in used:  # nothing to accept any more: the list only shrinks if someone takes these out
            print(f'::warning::{a["package"]} {a["version"]} is accepted in {ACCEPTED} but no longer reported; remove it')
    print(f'{len(set(where))} package versions in {len(sets)} lock/platform pairs; {failed} advisories need a look')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
