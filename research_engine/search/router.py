"""SearchRouter: fan a query out to providers concurrently, merge with reciprocal rank fusion, cache."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from ..cache import Cache, search_key
from ..config import Settings
from ..models import SearchHit, SearchResponse
from ..textutil import normalize_url
from .ddgs_provider import DdgsProvider
from .keyed import BraveProvider, ExaProvider, JinaProvider, SerperProvider, TavilyProvider
from .searxng import SearxngProvider
from .ai_search import KeenableProvider, ParallelProvider
from .verticals import ArxivProvider, GithubProvider, HackerNewsProvider, WikipediaProvider

log = logging.getLogger(__name__)
RRF_K = 60
FOCUS_VERTICALS = {
    "web": [],
    "news": [],
    "academic": ["arxiv", "wikipedia"],
    "code": ["github"],
    "discussion": ["hackernews"],
    "wiki": ["wikipedia"],
}


def rrf_merge(result_lists: list[list[SearchHit]], k: int = RRF_K) -> list[SearchHit]:
    merged: dict[str, SearchHit] = {}
    for hits in result_lists:
        for pos, h in enumerate(hits):
            key = normalize_url(h.url)
            contribution = 1.0 / (k + pos + 1)
            if key not in merged:
                merged[key] = h.model_copy(update={"score": contribution, "providers": list(h.providers or [h.provider])})
            else:
                m = merged[key]
                m.score += contribution
                for p in h.providers or [h.provider]:
                    if p not in m.providers:
                        m.providers.append(p)
                if not m.snippet and h.snippet:
                    m.snippet = h.snippet
                if not m.title and h.title:
                    m.title = h.title
                if not m.published and h.published:
                    m.published = h.published
    return sorted(merged.values(), key=lambda h: h.score, reverse=True)


def relax_query(query: str, keep: int = 5) -> str | None:
    """Shorten an over-specific query to its first `keep` content keywords (engines often return nothing for
    long natural-language queries)."""
    from ..textutil import tokenize

    words = tokenize(query)
    if len(words) <= keep:
        return None
    return " ".join(words[:keep])


def build_providers(settings: Settings) -> dict[str, object]:
    s, keys, t = settings.search, settings.keys, settings.search.timeout_s
    return {
        "ddgs": DdgsProvider(backend=s.ddgs_backend, region=s.region, timeout_s=t),
        "searxng": SearxngProvider(s.searxng_url, t),
        "brave": BraveProvider(keys.get("brave", []), t),
        "tavily": TavilyProvider(keys.get("tavily", []), t),
        "exa": ExaProvider(keys.get("exa", []), t),
        "serper": SerperProvider(keys.get("serper", []), t),
        "jina": JinaProvider(keys.get("jina", []), t),
        "parallel": ParallelProvider(keys.get("parallel", []), max(t, 20)),
        "keenable": KeenableProvider(keys.get("keenable", []), t),
        "wikipedia": WikipediaProvider(timeout_s=t),
        "arxiv": ArxivProvider(t),
        "github": GithubProvider(token=(keys.get("github") or [""])[0], timeout_s=t),
        "hackernews": HackerNewsProvider(t),
    }


@dataclass
class _Breaker:
    failures: int = 0
    open_until: float = 0.0
    trips: int = 0
    last_error: str = ""


class SearchRouter:
    def __init__(self, settings: Settings, cache: Cache | None = None, providers: dict[str, object] | None = None):
        self.settings = settings
        self.cache = cache
        self.providers = providers if providers is not None else build_providers(settings)
        self.general = [p for p in settings.search.providers if p in self.providers]
        s = settings.search
        self._breaker_failures = int(s.get("breaker_failures", 3))
        self._breaker_cooldown = float(s.get("breaker_cooldown_s", 60))
        mi = s.get("min_interval_s", {})
        self._min_interval = mi.as_dict() if hasattr(mi, "as_dict") else dict(mi or {})
        self._breakers: dict[str, _Breaker] = {}
        self._pace_locks: dict[str, asyncio.Lock] = {}
        self._last_call: dict[str, float] = {}

    def _open(self, name: str) -> bool:
        b = self._breakers.get(name)
        return bool(b and b.open_until > time.monotonic())

    def provider_names(self, focus: str = "web") -> list[str]:
        names = [n for n in self.general if self.providers[n].available() and not self._open(n)]
        for v in FOCUS_VERTICALS.get(focus, []):
            if v in self.providers and self.providers[v].available() and v not in names and not self._open(v):
                names.append(v)
        if not names:  # every breaker open: try them anyway rather than return nothing
            names = [n for n in self.general if self.providers[n].available()]
        return names

    def status(self) -> dict[str, bool]:
        return {n: bool(p.available()) and not self._open(n) for n, p in self.providers.items()}

    def health(self) -> dict[str, dict]:
        now = time.monotonic()
        out = {}
        for n, p in self.providers.items():
            b = self._breakers.get(n, _Breaker())
            pool = getattr(p, "pool", None)
            out[n] = {"available": bool(p.available()), "breaker_open_s": max(0, round(b.open_until - now)),
                      "consecutive_failures": b.failures, "last_error": b.last_error,
                      "keys": pool.status() if pool else None}
        return out

    def _record(self, name: str, ok: bool, error: str = "") -> None:
        b = self._breakers.setdefault(name, _Breaker())
        if ok:
            b.failures, b.trips = 0, 0
            return
        b.failures += 1
        b.last_error = error[:200]
        if b.failures >= self._breaker_failures:
            b.trips += 1
            b.open_until = time.monotonic() + min(900, self._breaker_cooldown * 2 ** (b.trips - 1))
            b.failures = 0
            log.warning("search provider %s tripped breaker for %.0fs: %s", name, b.open_until - time.monotonic(), error)

    async def _pace(self, name: str) -> None:
        gap = float(self._min_interval.get(name, 0) or 0)
        if gap <= 0:
            return
        lock = self._pace_locks.setdefault(name, asyncio.Lock())
        async with lock:
            wait = self._last_call.get(name, 0) + gap - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call[name] = time.monotonic()

    async def _one(self, name: str, query: str, max_results: int, time_range: str | None, focus: str):
        provider = self.providers[name]
        timeout = float(getattr(provider, "budget_s", None) or self.settings.search.timeout_s) + 3
        await self._pace(name)
        try:
            res = await asyncio.wait_for(
                provider.search(query, max_results=max_results, time_range=time_range, focus=focus), timeout)
        except asyncio.CancelledError:
            raise  # hedged out by the router: not the provider's fault, no breaker strike
        except BaseException as exc:
            self._record(name, False, f"{type(exc).__name__}: {exc}")
            raise
        self._record(name, True)
        return res

    async def _hedged(self, names, query, max_results, time_range, focus):
        """Run providers concurrently; after a quorum of hits, give stragglers `settle_s`, then cancel them."""
        s = self.settings.search
        quorum = int(s.get("quorum_hits", 8))
        settle = float(s.get("settle_s", 2.5))
        cap = float(s.get("max_wait_s", 15))
        tasks = {asyncio.create_task(self._one(n, query, max_results, time_range, focus)): n for n in names}
        lists, errors, used = [], {}, []
        start = time.monotonic()
        deadline = start + cap
        quorum_at: float | None = None
        pending = set(tasks)
        while pending:
            now = time.monotonic()
            limit = deadline if quorum_at is None else min(deadline, quorum_at + settle)
            if now >= limit:
                break
            done, pending = await asyncio.wait(pending, timeout=limit - now, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                name = tasks[t]
                exc = t.exception()
                if exc is not None:
                    errors[name] = f"{type(exc).__name__}: {str(exc)[:200]}" if str(exc) else type(exc).__name__
                    log.info("search provider %s failed: %s", name, errors[name])
                else:
                    used.append(name)
                    lists.append(t.result())
            if quorum_at is None and len({h.url for lst in lists for h in lst}) >= quorum:
                quorum_at = time.monotonic()
        for t in pending:  # stragglers: cancel and note it (no breaker strike)
            t.cancel()
            errors.setdefault(tasks[t], "skipped_slow")
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        return lists, errors, used

    async def search(self, query: str, *, max_results: int | None = None, focus: str = "web",
                     time_range: str | None = None, providers: list[str] | None = None) -> SearchResponse:
        max_results = max_results or self.settings.search.max_results
        names = [n for n in (providers or self.provider_names(focus)) if n in self.providers]
        key = search_key(query, focus, time_range, max_results, names)
        if self.cache:
            cached = self.cache.get_search(key, self.settings.search.cache_ttl_s)
            if cached:
                return cached
        lists, errors, used = await self._hedged(names, query, max_results, time_range, focus)
        hits = rrf_merge(lists)[: max_results * 2]
        relaxed = relax_query(query)
        if not hits and relaxed and relaxed != query and not getattr(self, "_relaxing", False):
            self._relaxing = True
            try:
                retry = await self.search(relaxed, max_results=max_results, focus=focus, time_range=time_range,
                                          providers=providers)
            finally:
                self._relaxing = False
            hits = retry.hits
            for k, v in retry.errors.items():
                errors.setdefault(k, v)
            used = sorted(set(used) | set(retry.providers_used))
        resp = SearchResponse(query=query, hits=hits, errors=errors, providers_used=used)
        degraded = any(v != "skipped_slow" for v in errors.values()) or not hits
        if self.cache and not degraded:  # never cache a degraded result (a provider failed or timed out)
            self.cache.put_search(key, resp)
        return resp
