"""Search provider protocol + shared helpers."""

from __future__ import annotations

from typing import Protocol

import httpx

from ..models import SearchHit

TIME_RANGES = {"day": "d", "week": "w", "month": "m", "year": "y"}


class SearchProvider(Protocol):
    name: str

    def available(self) -> bool: ...

    async def search(self, query: str, *, max_results: int, time_range: str | None, focus: str) -> list[SearchHit]: ...


def make_client(timeout_s: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout_s, follow_redirects=True,
                             headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JarvisResearch/0.1"})


def hit(url: str, title: str, snippet: str, provider: str, rank: int, published: str | None = None) -> SearchHit:
    return SearchHit(url=url, title=(title or "").strip(), snippet=(snippet or "").strip()[:600], provider=provider,
                     rank=rank, published=published or None, providers=[provider])
