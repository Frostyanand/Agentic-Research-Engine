"""Dependency container shared by the service, MCP and CLI (lets tests inject fakes)."""

from __future__ import annotations

from dataclasses import dataclass

from . import paths
from .cache import Cache
from .config import Settings, load_settings
from .fetch.fetcher import Fetcher
from .llm.router import LLMRouter
from .rank.models import Embedder, Reranker
from .search.router import SearchRouter


@dataclass
class Deps:
    settings: Settings
    cache: Cache
    search: SearchRouter
    fetcher: Fetcher
    embedder: Embedder | None
    reranker: Reranker | None
    llm: LLMRouter

    @classmethod
    def create(cls, settings: Settings | None = None, **overrides) -> "Deps":
        settings = settings or load_settings()
        cache = overrides.pop("cache", None) or Cache(paths.workspace() / "research_cache.db")
        r = settings.rank
        deps = cls(
            settings=settings,
            cache=cache,
            search=overrides.pop("search", None) or SearchRouter(settings, cache),
            fetcher=overrides.pop("fetcher", None) or Fetcher(settings, cache),
            embedder=overrides.pop("embedder", Embedder(r.embed_model, enabled=r.use_embeddings)),
            reranker=overrides.pop("reranker", Reranker(r.rerank_model, enabled=r.use_reranker)),
            llm=overrides.pop("llm", None) or LLMRouter(settings),
        )
        return deps

    async def close(self) -> None:
        await self.fetcher.close()
        await self.llm.close()
        self.cache.close()
