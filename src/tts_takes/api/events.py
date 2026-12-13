"""Thread-safe SSE EventBus and background JobManager for generation, engine installs, and downloads."""

import asyncio
import inspect
import json
import secrets as pysecrets
import threading
import time
import traceback

from ..models import DownloadCancelled


class JobCancelled(Exception):
    """Raised by a job's function when it stops because the job was cancelled (see JobManager.cancel)."""


class JobNotCancellable(Exception):
    """JobManager.cancel was asked for a job that has finished, or whose function cannot be cancelled."""


CANCELLED = (JobCancelled, DownloadCancelled)  # what a job's function raises when it stopped on request


def _cancel_call(fn):
    """How to hand a job's function its cancel event: 'keyword' (it has a `cancel_event` parameter), 'positional' (a
    second positional parameter without a default, as in `lambda log, cancel_event: ...`), or None (it takes only
    `log`, so it cannot be cancelled)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return None
    p = params.get('cancel_event')
    if p is not None and p.kind in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
        return 'keyword'
    kinds = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    required = [p for p in params.values() if p.kind in kinds and p.default is inspect.Parameter.empty]
    return 'positional' if len(required) >= 2 else None


class EventBus:
    """Broadcasts JSON events from synchronous worker threads to async SSE clients."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subs = []  # [(loop, asyncio.Queue)]

    def subscribe(self, loop):
        q = asyncio.Queue(maxsize=256)
        with self._lock:
            self._subs.append((loop, q))
        return q

    def unsubscribe(self, q):
        with self._lock:
            self._subs = [(lp, sq) for lp, sq in self._subs if sq is not q]

    def subscriber_count(self):
        """How many SSE clients are listening right now."""
        with self._lock:
            return len(self._subs)

    def has_subscribers(self):
        """Whether anyone listens (the external-change watcher only looks at the disk while someone does)."""
        return self.subscriber_count() > 0

    def publish(self, event, data):
        payload = {'event': event, 'data': data, 'ts': time.time()}
        with self._lock:
            subs = list(self._subs)
        for loop, q in subs:
            if loop.is_closed():
                continue

            def _put(queue=q, item=payload):
                if queue.full():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    queue.put_nowait(item)
                except asyncio.QueueFull:
                    pass

            try:
                loop.call_soon_threadsafe(_put)
            except RuntimeError:
                pass


def format_sse(event, data):
    return f'event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'


class JobManager:
    """Tracks background jobs and streams progress/log updates through the EventBus."""

    def __init__(self, bus: EventBus):
        self.bus = bus
        self._lock = threading.Lock()
        self._jobs = []
        self._cancel_events = {}  # job id -> threading.Event, for jobs still queued or running (not in the job dicts)
        self._finished_at = {}  # project id -> time.monotonic() when a job of that project last ended

    def list(self, project_id=None, limit=40):
        with self._lock:
            items = list(self._jobs)
        if project_id:
            items = [j for j in items if j.get('project_id') == project_id]
        return [self._public(j) for j in items[-limit:]][::-1]

    def get(self, job_id):
        with self._lock:
            for j in self._jobs:
                if j['id'] == job_id:
                    return self._public(j)
        return None

    def active_for(self, project_id):
        with self._lock:
            return [
                self._public(j) for j in self._jobs if j.get('project_id') == project_id and j['status'] in ('queued', 'running')
            ]

    def _public(self, j):
        return {**j, 'logs': list(j['logs'][-50:])}

    def finished_within(self, project_id, seconds):
        """Whether a job of this project ended (done, failed or cancelled) in the last `seconds`."""
        with self._lock:
            t = self._finished_at.get(project_id)
        return t is not None and time.monotonic() - t < seconds

    def cancel(self, job_id):
        """Ask a running job to stop: its function sees its cancel event set and stops at the next chance it gets
        (the job then ends as 'cancelled'). Returns the job, None if there is no such job; raises JobNotCancellable if
        it has finished or its function takes no cancel event."""
        with self._lock:
            job = next((j for j in self._jobs if j['id'] == job_id), None)
            if job is None:
                return None
            if job['status'] not in ('queued', 'running'):
                raise JobNotCancellable(f'job {job_id} has already finished ({job["status"]})')
            ev = self._cancel_events.get(job_id)
            if not job.get('cancellable') or ev is None:
                raise JobNotCancellable(f'job {job_id} ({job["kind"]}) cannot be cancelled')
            ev.set()
            job['message'] = 'Cancelling…'
            snap = self._public(job)
        self.bus.publish('job', snap)
        return snap

    def start(self, kind, label, fn, project_id=None, meta=None):
        """Run `fn(log)` in a thread as a job. A function that also takes a cancel event (a second positional
        parameter, or one called `cancel_event`) is given a threading.Event that `cancel()` sets; it should stop
        when it is set (raising JobCancelled, or anything else, or returning)."""
        how = _cancel_call(fn)
        cancel_event = threading.Event()
        job = {
            'id': f'job_{pysecrets.token_hex(4)}',
            'kind': kind,
            'label': label,
            'project_id': project_id,
            'meta': dict(meta or {}),
            'status': 'queued',
            'progress': None,
            'message': 'Queued',
            'logs': [],
            'result': None,
            'error': None,
            'created': time.strftime('%Y-%m-%dT%H:%M:%S'),
            'finished': None,
            'cancellable': how is not None,
        }
        with self._lock:
            self._jobs.append(job)
            if len(self._jobs) > 200:
                self._jobs = self._jobs[-200:]
            self._cancel_events[job['id']] = cancel_event
        self.bus.publish('job', self._public(job))

        def log(msg, progress=None):
            text = str(msg).strip()
            with self._lock:
                if text:
                    if not cancel_event.is_set():  # keeps saying 'Cancelling…' until it has stopped
                        job['message'] = text[-240:]
                    job['logs'].append(text)
                if progress is not None:
                    job['progress'] = max(0, min(100, int(progress)))
                snap = self._public(job)
            self.bus.publish('job', snap)

        def call():
            if cancel_event.is_set():  # cancelled while still queued
                raise JobCancelled('cancelled before it started')
            if how == 'positional':
                return fn(log, cancel_event)
            if how == 'keyword':
                return fn(log, cancel_event=cancel_event)
            return fn(log)

        def cancelled():
            with self._lock:
                job['status'] = 'cancelled'
                job['message'] = 'Cancelled'
                job['error'] = None
                job['finished'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                job['logs'].append('Cancelled.')
                snap = self._public(job)
            self.bus.publish('job', snap)
            if project_id:  # whatever it finished before it stopped is kept
                self.bus.publish('project_changed', {'project_id': project_id, 'kind': kind, 'job_id': job['id']})
            if kind.startswith('engine_'):
                self.bus.publish('hub_changed', {'kind': kind, 'job_id': job['id'], 'status': 'cancelled'})

        def work():
            with self._lock:
                job['status'] = 'running'
                if not cancel_event.is_set():
                    job['message'] = 'Starting...'
                snap = self._public(job)
            self.bus.publish('job', snap)
            try:
                try:
                    res = call()
                finally:
                    if kind.startswith('engine_'):  # installed, downloaded, updated (or stopped half-way)
                        from . import engine_ops

                        engine_ops.invalidate_hub_cache()
                if cancel_event.is_set():  # it noticed, and returned early
                    cancelled()
                    return
                with self._lock:
                    job['status'] = 'done'
                    job['progress'] = 100
                    job['result'] = res
                    job['finished'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                    if not job['message'] or job['message'] in ('Starting...', 'Cancelling…'):  # (finished first)
                        job['message'] = 'Completed'
                    snap = self._public(job)
                self.bus.publish('job', snap)
                if project_id:
                    self.bus.publish('project_changed', {'project_id': project_id, 'kind': kind, 'job_id': job['id']})
                elif kind.startswith('engine_'):
                    self.bus.publish('hub_changed', {'kind': kind, 'job_id': job['id']})
            except BaseException as e:
                if isinstance(e, KeyboardInterrupt):
                    raise
                if isinstance(e, CANCELLED) or cancel_event.is_set():  # stopped on request, however it stopped
                    cancelled()
                    return
                if not isinstance(e, SystemExit):
                    traceback.print_exc()
                err = str(e.code if isinstance(e, SystemExit) and e.code is not None else e)[-600:]
                with self._lock:
                    job['status'] = 'failed'
                    job['error'] = err
                    job['message'] = err
                    job['finished'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                    snap = self._public(job)
                self.bus.publish('job', snap)
                if kind.startswith('engine_') and not project_id:  # a half-done install changes the hub too
                    self.bus.publish('hub_changed', {'kind': kind, 'job_id': job['id'], 'status': 'failed'})
            finally:
                with self._lock:
                    self._cancel_events.pop(job['id'], None)
                    if project_id:
                        self._finished_at[project_id] = time.monotonic()

        threading.Thread(target=work, daemon=True).start()
        return self._public(job)
