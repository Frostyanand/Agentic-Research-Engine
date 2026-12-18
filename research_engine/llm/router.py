"""Choose an LLM backend per role (planner/writer prefer cloud, worker/verifier prefer local) with health caching."""

from __future__ import annotations

import asyncio
import time

from ..config import Settings
from .ollama_core import CoreOllamaClient
from .openai_compat import OpenAICompatClient


class LLMUnavailable(Exception):
    pass


class _Limited:
    """Wrap a client with a concurrency semaphore and a call counter."""

    def __init__(self, client, limit: int):
        self.client = client
        self.name = client.name
        self._sem = asyncio.Semaphore(limit)
        self.calls = 0

    async def complete(self, messages, **kw) -> str:
        async with self._sem:
            self.calls += 1
            return await self.client.complete(messages, **kw)

    async def healthy(self) -> bool:
        return await self.client.healthy()

    async def close(self) -> None:
        await self.client.close()


class _Failover:
    """A role's client: primary backend, and on any error one retry on the next healthy backend."""

    def __init__(self, router: "LLMRouter", names: list[str]):
        self.router = router
        self.names = names
        self.name = router.backends[names[0]].name

    async def complete(self, messages, **kw) -> str:
        last: Exception | None = None
        for i, n in enumerate(self.names):
            if i > 0 and not await self.router._is_healthy(n):
                continue
            try:
                out = await self.router.backends[n].complete(messages, **kw)
                if i > 0:
                    self.name = self.router.backends[n].name
                return out
            except Exception as exc:  # timeout, 5xx, upstream exhausted
                last = exc
                self.router.mark_failed(n)
        raise LLMUnavailable(f"all LLM backends failed: {last}") from last

    async def healthy(self) -> bool:
        return True

    async def close(self) -> None:
        return None


class LLMRouter:
    def __init__(self, settings: Settings, backends: dict | None = None):
        s = settings.llm
        self.settings = settings
        self.mode = s.mode
        self.roles = s.roles.as_dict()
        if backends is None:
            backends = {
                "local": CoreOllamaClient(core_url=s.core_url, model=s.local_model, domain=s.local_domain,
                                          num_ctx=s.local_num_ctx, priority=s.local_priority, timeout_s=s.timeout_s,
                                          models_dir=s.get("local_models_dir", "")),
                "cloud": OpenAICompatClient(base_url=s.cloud_url, model=s.cloud_model, api_key=s.cloud_api_key,
                                            timeout_s=s.timeout_s),
            }
        limits = {"local": s.local_concurrency, "cloud": s.cloud_concurrency}
        self.backends = {k: _Limited(v, limits.get(k, 2)) for k, v in backends.items()}
        self._health: dict[str, tuple[float, bool]] = {}
        self._health_ttl = s.health_cache_s

    async def _is_healthy(self, name: str) -> bool:
        cached = self._health.get(name)
        if cached and time.monotonic() - cached[0] < self._health_ttl:
            return cached[1]
        ok = await self.backends[name].healthy()
        self._health[name] = (time.monotonic(), ok)
        return ok

    def mark_failed(self, name: str) -> None:
        # stays "unhealthy" for failed_backoff_s (health cache entries are timestamped; push it into the future)
        backoff = float(self.settings.llm.get("failed_backoff_s", 120))
        self._health[name] = (time.monotonic() + max(0.0, backoff - self._health_ttl), False)

    def order_for(self, role: str) -> list[str]:
        if self.mode in ("local", "cloud"):
            return [self.mode]
        first = self.roles.get(role, "local")
        return [first, "cloud" if first == "local" else "local"]

    async def get(self, role: str):
        order = [n for n in self.order_for(role) if n in self.backends]
        for i, name in enumerate(order):
            if await self._is_healthy(name):
                return _Failover(self, order[i:])
        raise LLMUnavailable(f"no healthy LLM backend for role {role!r} (tried {order})")

    async def status(self) -> dict[str, bool]:
        names = list(self.backends)
        results = await asyncio.gather(*(self._is_healthy(n) for n in names))
        return dict(zip(names, results))

    @property
    def calls(self) -> int:
        return sum(b.calls for b in self.backends.values())

    async def close(self) -> None:
        for b in self.backends.values():
            await b.close()
