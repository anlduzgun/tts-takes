"""Thread-safe SSE EventBus and background JobManager for generation, engine installs, and downloads."""

import asyncio
import json
import secrets as pysecrets
import threading
import time
import traceback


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

    def start(self, kind, label, fn, project_id=None, meta=None):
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
        }
        with self._lock:
            self._jobs.append(job)
            if len(self._jobs) > 200:
                self._jobs = self._jobs[-200:]
        self.bus.publish('job', self._public(job))

        def log(msg, progress=None):
            text = str(msg).strip()
            with self._lock:
                if text:
                    job['message'] = text[-240:]
                    job['logs'].append(text)
                if progress is not None:
                    job['progress'] = max(0, min(100, int(progress)))
                snap = self._public(job)
            self.bus.publish('job', snap)

        def work():
            with self._lock:
                job['status'] = 'running'
                job['message'] = 'Starting...'
                snap = self._public(job)
            self.bus.publish('job', snap)
            try:
                res = fn(log)
                with self._lock:
                    job['status'] = 'done'
                    job['progress'] = 100
                    job['result'] = res
                    job['finished'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                    if not job['message'] or job['message'] == 'Starting...':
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

        threading.Thread(target=work, daemon=True).start()
        return self._public(job)
