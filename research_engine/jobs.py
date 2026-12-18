"""Background research jobs with progress events, cancellation, SSE subscription and persistence."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid

from .models import Event, JobStatus


class JobManager:
    def __init__(self, cache=None, max_concurrent: int = 2, keep_events: int = 200, activity=None):
        self.cache = cache
        self.activity = activity  # CoreActivityLease (or None): keeps Core from evicting us mid-job
        self._sem = asyncio.Semaphore(max_concurrent)
        self.jobs: dict[str, JobStatus] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._cancel: dict[str, asyncio.Event] = {}
        self._cond: dict[str, asyncio.Condition] = {}
        self.keep_events = keep_events

    def _emitter(self, job_id: str):
        def emit(type_: str, message: str = "", data: dict | None = None) -> None:
            job = self.jobs[job_id]
            ev = Event(seq=len(job.events) and job.events[-1].seq + 1, type=type_, message=message, data=data or {},
                       ts=time.time())
            job.events.append(ev)
            if len(job.events) > self.keep_events:
                job.events = job.events[-self.keep_events:]
            progress = {"plan": 0.1, "search": None, "fetch": None, "notes": None, "reflect": 0.7, "write": 0.85,
                        "verify": 0.95, "done": 1.0}.get(type_)
            if progress:
                job.progress = max(job.progress, progress)
            elif type_ in ("fetch", "notes"):
                job.progress = min(0.69, job.progress + 0.05)
            cond = self._cond.get(job_id)
            if cond:
                asyncio.ensure_future(self._notify(cond))
        return emit

    @staticmethod
    async def _notify(cond: asyncio.Condition) -> None:
        async with cond:
            cond.notify_all()

    def start(self, kind: str, params: dict, factory, priority: bool = False) -> str:
        """factory(emit, cancel_event) -> awaitable[Answer]. priority=True (quick answers) skips the deep-job queue."""
        job_id = uuid.uuid4().hex[:12]
        self.jobs[job_id] = JobStatus(id=job_id, kind=kind, params=params, created=time.time())
        self._cancel[job_id] = asyncio.Event()
        self._cond[job_id] = asyncio.Condition()
        self._tasks[job_id] = asyncio.create_task(self._run(job_id, factory, priority))
        return job_id

    async def _run(self, job_id: str, factory, priority: bool = False) -> None:
        job = self.jobs[job_id]
        emit = self._emitter(job_id)
        try:
            async with (contextlib.nullcontext() if priority else self._sem):
                if self._cancel[job_id].is_set():
                    raise asyncio.CancelledError()
                job.state = "running"
                emit("start", f"{job.kind} started")
                if self.activity:
                    await self.activity.job_started()
                try:
                    job.result = await factory(emit, self._cancel[job_id])
                finally:
                    if self.activity:
                        await asyncio.shield(self.activity.job_finished())
                job.state = "done"
                job.progress = 1.0
        except asyncio.CancelledError:
            job.state = "cancelled"
            emit("cancelled", "job cancelled")
        except Exception as exc:
            job.state = "error"
            job.error = f"{type(exc).__name__}: {exc}"
            emit("error", job.error)
        finally:
            job.finished = time.time()
            if self.cache is not None:
                try:
                    self.cache.put_job(job)
                except Exception:
                    pass
            await self._notify(self._cond[job_id])

    def get(self, job_id: str) -> JobStatus | None:
        job = self.jobs.get(job_id)
        if job is None and self.cache is not None:
            job = self.cache.get_job(job_id)
        return job

    def cancel(self, job_id: str) -> bool:
        if job_id not in self.jobs or self.jobs[job_id].state in ("done", "error", "cancelled"):
            return False
        self._cancel[job_id].set()
        task = self._tasks.get(job_id)
        if task:
            task.cancel()
        return True

    async def wait(self, job_id: str, timeout: float | None = None) -> JobStatus:
        task = self._tasks.get(job_id)
        if task:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout)
            except asyncio.TimeoutError:
                pass
        return self.jobs[job_id]

    async def events(self, job_id: str, after: int = -1):
        """Async iterator of events (SSE). Ends when the job finishes."""
        cond = self._cond[job_id]
        while True:
            job = self.jobs[job_id]
            for ev in [e for e in job.events if e.seq > after]:
                after = ev.seq
                yield ev
            if job.state in ("done", "error", "cancelled"):
                return
            async with cond:
                try:
                    await asyncio.wait_for(cond.wait(), 15)
                except asyncio.TimeoutError:
                    yield Event(seq=after, type="ping", ts=time.time())

    async def shutdown(self) -> None:
        for job_id in list(self._tasks):
            self.cancel(job_id)
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)
