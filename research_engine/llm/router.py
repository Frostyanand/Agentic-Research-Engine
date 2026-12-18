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
        self._health[name] = (time.monotonic(), False)

    def order_for(self, role: str) -> list[str]:
        if self.mode in ("local", "cloud"):
            return [self.mode]
        first = self.roles.get(role, "local")
        return [first, "cloud" if first == "local" else "local"]

    async def get(self, role: str):
        for name in self.order_for(role):
            if name in self.backends and await self._is_healthy(name):
                return self.backends[name]
        raise LLMUnavailable(f"no healthy LLM backend for role {role!r} (tried {self.order_for(role)})")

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
