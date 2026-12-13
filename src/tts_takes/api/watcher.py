"""Notice changes made to registered projects outside the studio (an MCP agent, the terminal, Obsidian, a text editor)
and tell the open studio pages through the SSE bus as `project_changed` events:

    {"project_id", "source": "watcher", "external", "notebooks_changed", "script_changed"}

Only cheap `os.stat` calls (mtime + size) are made, and only while someone listens. Per project it looks at
tts-takes.toml, the script, `<out>/log.jsonl` (every change through the store adds to it), `notebooks/*.lab.json` and
`lines/*.md`. The paths are read from the project's toml once and again only when the toml itself changes, so a
broken or missing project costs a failed stat and nothing else. The first look at a project is its baseline.
"""

import asyncio
import os
import re
import sys
import time

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from .. import projects

INTERVAL_S = 1.2
STUDIO_QUIET_S = 3.0  # a change this soon after the studio itself changed the project is the studio's own
MUTATING = ('POST', 'PUT', 'PATCH', 'DELETE')
_PROJECT_PATH = re.compile(r'^/api/projects/([^/]+)/.+')


def mutated_project(method, path):
    """The project id a studio request changes (POST/PUT/PATCH/DELETE on /api/projects/{pid}/...), or None."""
    if method not in MUTATING:
        return None
    m = _PROJECT_PATH.match(path or '')
    return m.group(1) if m else None


def _stat(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _dir_stats(folder, suffix):
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.endswith(suffix) and not e.name.startswith('.'):
                    try:
                        if e.is_file():
                            st = e.stat()
                            out.append((e.name, st.st_mtime_ns, st.st_size))
                    except OSError:
                        continue
    except OSError:
        return ()
    return tuple(sorted(out))


def resolve_paths(config):
    """The files to watch of a project, from its toml alone (as Project resolves them); None if it cannot be read."""
    root = os.path.dirname(config)

    def path(p):
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(root, os.path.expanduser(p)))

    try:
        with open(config, 'rb') as f:
            cfg = tomllib.load(f)
        out = path(cfg.get('out', 'takes'))
        return {
            'script': path(cfg.get('script', 'script.txt')),
            'log': os.path.join(out, 'log.jsonl'),
            'notebooks': path(cfg.get('notebooks', 'notebooks')),
            'lines': path(cfg.get('lines', 'lines')),
        }
    except (OSError, ValueError, TypeError, AttributeError):  # missing, unreadable or broken (TOMLDecodeError is a ValueError)
        return None


def signature(config, paths, config_stat=None):
    """What the watched files of a project look like now: {'script', 'notebooks', 'other'}."""
    toml = config_stat if config_stat is not None else _stat(config)
    if not paths:
        return {'script': (toml, None), 'notebooks': (), 'other': ()}
    return {
        'script': (toml, _stat(paths['script'])),
        'notebooks': _dir_stats(paths['notebooks'], '.lab.json'),
        'other': (_stat(paths['log']), _dir_stats(paths['lines'], '.md')),
    }


def diff(old, new):
    """None when nothing changed, else {'script_changed', 'notebooks_changed'}."""
    if old == new:
        return None
    return {
        'script_changed': old.get('script') != new.get('script'),
        'notebooks_changed': old.get('notebooks') != new.get('notebooks'),
    }


class ProjectWatcher:
    """Remembers what every registered project looked like at the last look; `scan()` says which changed since."""

    def __init__(self, configs=None):
        self._configs = configs or projects.load
        self._paths = {}  # config -> (toml stat, paths)
        self._sigs = {}  # config -> signature at the last look

    def reset(self):
        """Forget what was seen: the next scan is a new baseline (used while nobody listens)."""
        self._sigs.clear()

    def scan(self):
        """One look at every registered project. Returns [(project id, diff)] for those that changed since the last
        look; a project seen for the first time is only remembered."""
        try:
            configs = list(self._configs())
        except (SystemExit, OSError, ValueError):  # a broken projects.toml: nothing to watch until it is fixed
            return []
        changes = []
        for config in configs:
            toml = _stat(config)
            cached = self._paths.get(config)
            if cached is None or cached[0] != toml:
                cached = (toml, resolve_paths(config) if toml else None)
                self._paths[config] = cached
            sig = signature(config, cached[1], toml)
            old = self._sigs.get(config)
            self._sigs[config] = sig
            if old is None:
                continue
            d = diff(old, sig)
            if d:
                changes.append((projects.pid(config), d))
        for gone in set(self._sigs) - set(configs):
            self._sigs.pop(gone, None)
            self._paths.pop(gone, None)
        return changes


class StudioActivity:
    """When the studio itself last changed each project, so its own changes are not announced as external."""

    def __init__(self, jobs=None, quiet_s=STUDIO_QUIET_S, clock=time.monotonic):
        self.jobs = jobs
        self.quiet_s = quiet_s
        self.clock = clock
        self._touched = {}

    def touch(self, project_id):
        self._touched[project_id] = self.clock()

    def busy(self, project_id):
        """Whether the studio changed this project within `quiet_s`, or has a job for it running or just ended."""
        t = self._touched.get(project_id)
        if t is not None and self.clock() - t < self.quiet_s:
            return True
        if self.jobs is not None:
            if self.jobs.active_for(project_id):
                return True
            if self.jobs.finished_within(project_id, self.quiet_s):
                return True
        return False


def event_for(project_id, change, studio_busy):
    return {
        'project_id': project_id,
        'source': 'watcher',
        'external': not studio_busy,
        'notebooks_changed': bool(change['notebooks_changed']),
        'script_changed': bool(change['script_changed']),
    }


def tick(bus, watcher, activity):
    """One look, published (synchronous; the loop runs the disk part in a thread). Returns the events sent."""
    if not bus.has_subscribers():
        watcher.reset()
        return []
    events = [event_for(pid, d, activity.busy(pid)) for pid, d in watcher.scan()]
    for e in events:
        bus.publish('project_changed', e)
    return events


async def watch(bus, watcher, activity, interval=INTERVAL_S):
    """Look every `interval` seconds while someone listens, until cancelled."""
    while True:
        await asyncio.sleep(interval)
        if not bus.has_subscribers():
            watcher.reset()
            continue
        try:
            changes = await asyncio.to_thread(watcher.scan)
        except Exception as e:  # a watcher must never take the studio down
            print(f'tts-takes: watching projects failed: {e}', file=sys.stderr)
            continue
        for pid, d in changes:
            bus.publish('project_changed', event_for(pid, d, activity.busy(pid)))
