"""Choose an LLM backend per role (planner/writer prefer cloud, worker/verifier prefer local) with health caching."""

from __future__ import annotations

import asyncio
import time

from ..config import Settings
from .ollama_core import CoreOllamaClient
from .master import Master, RemoteMasterClient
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

    def __init__(self, router: "LLMRouter", names: list[str], role: str = ""):
        self.router = router
        self.names = names
        self.role = role
        self.name = router.client_for(names[0], role).name

    async def complete(self, messages, **kw) -> str:
        last: Exception | None = None
        for i, n in enumerate(self.names):
            if i > 0 and not await self.router._is_healthy(n):
                continue
            try:
                client = self.router.client_for(n, self.role)
                out = await client.complete(messages, **kw)
                if i > 0:
                    self.name = client.name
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
                "remote": RemoteMasterClient(Master(s.core_url, "research-engine")),
            }
        limits = {"local": s.local_concurrency, "cloud": s.cloud_concurrency, "remote": 2}  # it has one lane for modules; a second waits
        self.backends = {k: _Limited(v, limits.get(k, 2)) for k, v in backends.items()}
        self._limits = limits
        models = s.get("cloud_models")
        self._role_cloud: dict[str, _Limited] = self._build_role_cloud(
            models.as_dict() if hasattr(models, "as_dict") else dict(models or {}))
        base = self.backends.get("remote")
        self._role_remote: dict[str, _Limited] = {}
        if base is not None and isinstance(base.client, RemoteMasterClient):
            for role in ("planner", "writer", "worker", "verifier"):
                limited = _Limited(base.client.for_role(role), limits["remote"])
                limited._sem = base._sem
                self._role_remote[role] = limited
        self._health: dict[str, tuple[float, bool]] = {}
        self._health_ttl = s.health_cache_s

    def _build_role_cloud(self, models: dict) -> dict[str, "_Limited"]:
        """Per-role cloud models share the cloud backend's health + concurrency but send their own model name."""
        out: dict[str, _Limited] = {}
        s = self.settings.llm
        base = self.backends.get("cloud")
        if base is not None and isinstance(base.client, OpenAICompatClient):
            for role, name in models.items():
                if name and name != "auto" and name != base.client.model:
                    client = OpenAICompatClient(base_url=s.cloud_url, model=name, api_key=s.cloud_api_key,
                                                timeout_s=s.timeout_s)
                    limited = _Limited(client, self._limits.get("cloud", 4))
                    limited._sem = base._sem  # one concurrency budget for the whole router
                    out[role] = limited
        return out

    def derive(self, roles: dict | None = None, cloud_models: dict | None = None) -> "LLMRouter":
        """A variant of this router for one research run (a protocol profile): same backends, health and concurrency
        budgets, different role->backend preferences and/or per-role cloud model names."""
        import copy

        r = copy.copy(self)
        r.roles = {**self.roles, **(roles or {})}
        if cloud_models is not None:
            base = self.settings.llm.get("cloud_models")
            merged = {**(base.as_dict() if hasattr(base, "as_dict") else {}), **cloud_models}
            r._role_cloud = self._build_role_cloud(merged)
        return r

    async def _is_healthy(self, name: str) -> bool:
        if name == "remote":  # it keeps its own short memory; a minute-old answer could send pages to a machine that is gone
            return await self.backends[name].healthy()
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
        if first == "local":  # asked for, by a local or hybrid profile
            return ["local", "cloud"]
        return ["remote", "cloud", "local"]

    def client_for(self, backend: str, role: str):
        if backend == "cloud" and role in self._role_cloud:
            return self._role_cloud[role]
        if backend == "remote" and role in self._role_remote:
            return self._role_remote[role]
        return self.backends[backend]

    async def get(self, role: str):
        order = [n for n in self.order_for(role) if n in self.backends]
        for i, name in enumerate(order):
            if await self._is_healthy(name):
                return _Failover(self, order[i:], role)
        raise LLMUnavailable(f"no healthy LLM backend for role {role!r} (tried {order})")

    async def status(self) -> dict[str, bool]:
        names = list(self.backends)
        results = await asyncio.gather(*(self._is_healthy(n) for n in names))
        return dict(zip(names, results))

    @property
    def calls(self) -> int:
        return sum(b.calls for b in [*self.backends.values(), *self._role_cloud.values(), *self._role_remote.values()])

    async def close(self) -> None:
        for b in list(self.backends.values()) + list(self._role_cloud.values()):
            await b.close()
