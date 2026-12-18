"""SearchRouter: fan a query out to providers concurrently, merge with reciprocal rank fusion, cache."""

from __future__ import annotations

import asyncio
import logging

from ..cache import Cache, search_key
from ..config import Settings
from ..models import SearchHit, SearchResponse
from ..textutil import normalize_url
from .ddgs_provider import DdgsProvider
from .keyed import BraveProvider, ExaProvider, JinaProvider, SerperProvider, TavilyProvider
from .searxng import SearxngProvider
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
        "brave": BraveProvider(keys.get("brave", ""), t),
        "tavily": TavilyProvider(keys.get("tavily", ""), t),
        "exa": ExaProvider(keys.get("exa", ""), t),
        "serper": SerperProvider(keys.get("serper", ""), t),
        "jina": JinaProvider(keys.get("jina", ""), t),
        "wikipedia": WikipediaProvider(timeout_s=t),
        "arxiv": ArxivProvider(t),
        "github": GithubProvider(timeout_s=t),
        "hackernews": HackerNewsProvider(t),
    }


class SearchRouter:
    def __init__(self, settings: Settings, cache: Cache | None = None, providers: dict[str, object] | None = None):
        self.settings = settings
        self.cache = cache
        self.providers = providers if providers is not None else build_providers(settings)
        self.general = [p for p in settings.search.providers if p in self.providers]

    def provider_names(self, focus: str = "web") -> list[str]:
        names = [n for n in self.general if self.providers[n].available()]
        for v in FOCUS_VERTICALS.get(focus, []):
            if v in self.providers and self.providers[v].available() and v not in names:
                names.append(v)
        return names

    def status(self) -> dict[str, bool]:
        return {n: bool(p.available()) for n, p in self.providers.items()}

    async def _one(self, name: str, query: str, max_results: int, time_range: str | None, focus: str):
        provider = self.providers[name]
        timeout = float(getattr(provider, "budget_s", None) or self.settings.search.timeout_s) + 3
        return await asyncio.wait_for(
            provider.search(query, max_results=max_results, time_range=time_range, focus=focus), timeout)

    async def search(self, query: str, *, max_results: int | None = None, focus: str = "web",
                     time_range: str | None = None, providers: list[str] | None = None) -> SearchResponse:
        max_results = max_results or self.settings.search.max_results
        names = [n for n in (providers or self.provider_names(focus)) if n in self.providers]
        key = search_key(query, focus, time_range, max_results, names)
        if self.cache:
            cached = self.cache.get_search(key, self.settings.search.cache_ttl_s)
            if cached:
                return cached
        results = await asyncio.gather(*(self._one(n, query, max_results, time_range, focus) for n in names),
                                       return_exceptions=True)
        lists, errors, used = [], {}, []
        for name, res in zip(names, results):
            if isinstance(res, BaseException):
                errors[name] = f"{type(res).__name__}: {str(res)[:200]}" if str(res) else type(res).__name__
                log.info("search provider %s failed: %s", name, errors[name])
            else:
                used.append(name)
                lists.append(res)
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
        if self.cache and not errors:  # never cache a degraded result (a provider failed or timed out)
            self.cache.put_search(key, resp)
        return resp
