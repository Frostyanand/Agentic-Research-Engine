"""Tell Jarvis Core the research engine is busy while background jobs run.

Core's reaper evicts on-demand modules that have no active Core lease and no in-flight proxied request (idle TTL
or memory pressure). A deep-research job that does all its LLM work in the cloud holds no lease, so Core would
evict the engine mid-job. While at least one job is running we hold a zero-VRAM `managed-worker` lease (CPU work,
priority 30, so it never competes for the GPU), heartbeat it, and release it when the last job ends."""

from __future__ import annotations

import asyncio
import logging

import httpx

log = logging.getLogger(__name__)


class CoreActivityLease:
    def __init__(self, core_url: str, enabled: bool = True, ttl_sec: int = 180, linger_s: float = 240.0):
        self.core_url = core_url.rstrip("/")
        self.enabled = enabled
        self.ttl_sec = ttl_sec
        # Keep the lease this long after the last request/job ends. Clients on the direct port don't touch Core's
        # idle clock, so releasing at once lets Core evict the engine before a poller has fetched the job result.
        self.linger_s = linger_s
        self._release_task: asyncio.Task | None = None
        self.lease_id: str | None = None
        self._active = 0
        self._lock = asyncio.Lock()
        self._hb: asyncio.Task | None = None

    async def _post(self, path: str, body: dict, timeout: float = 10) -> dict:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(self.core_url + path, json=body)
            return r.json() if r.headers.get("content-type", "").startswith("application/json") else {}

    async def job_started(self) -> None:
        if not self.enabled:
            return
        async with self._lock:
            self._active += 1
            if self._release_task:
                self._release_task.cancel()
                self._release_task = None
            if self.lease_id:
                return
            try:
                d = await self._post("/v1/runtime/acquire", {
                    "module": "research-engine", "engine": "managed-worker", "model": "research-jobs",
                    "vram_est_mb": 0, "ram_est_mb": 600, "priority": 30, "ttl_sec": self.ttl_sec})
                # No worker_pid: Core kills the lease's worker process on release, and that would be this service.
                self.lease_id = d.get("lease_id")
                if self.lease_id:
                    self._hb = asyncio.create_task(self._heartbeat())
                    log.info("holding Core activity lease %s", self.lease_id)
            except Exception as exc:  # Core not running (standalone mode): nothing to protect against
                log.debug("no Core activity lease: %s", exc)

    async def _heartbeat(self) -> None:
        while self.lease_id:
            await asyncio.sleep(max(15, self.ttl_sec // 3))
            try:
                await self._post("/v1/runtime/heartbeat", {"lease_id": self.lease_id}, 5)
            except Exception:
                pass

    async def job_finished(self) -> None:
        if not self.enabled:
            return
        async with self._lock:
            self._active = max(0, self._active - 1)
            if self._active or not self.lease_id:
                return
            if self.linger_s > 0:
                if self._release_task:
                    self._release_task.cancel()
                self._release_task = asyncio.create_task(self._release_later())
                return
        await self._release()

    async def _release_later(self) -> None:
        try:
            await asyncio.sleep(self.linger_s)
        except asyncio.CancelledError:
            return
        async with self._lock:
            if self._active:
                return
            self._release_task = None
        await self._release()

    async def _release(self) -> None:
        lease, self.lease_id = self.lease_id, None
        if not lease:
            return
        if self._hb:
            self._hb.cancel()
        try:
            await self._post("/v1/runtime/release", {"lease_id": lease}, 10)
        except Exception:
            pass

    async def close(self) -> None:
        if self._release_task:
            self._release_task.cancel()
        self._active = 0
        await self._release()
