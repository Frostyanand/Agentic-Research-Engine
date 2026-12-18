"""Free, keyless metasearch via the `ddgs` library (Bing, Brave, DuckDuckGo, Google, Mojeek, Yandex, Wikipedia...)."""

from __future__ import annotations

import asyncio

from ..models import SearchHit
from .base import TIME_RANGES, hit


class DdgsProvider:
    name = "ddgs"

    def __init__(self, *, backend: str = "auto", region: str = "us-en", timeout_s: float = 12):
        self.backend = backend
        self.region = region
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return True

    def _run(self, query: str, max_results: int, time_range: str | None, focus: str) -> list[dict]:
        from ddgs import DDGS

        kwargs = {"region": self.region, "safesearch": "moderate", "max_results": max_results,
                  "timelimit": TIME_RANGES.get(time_range or ""), "backend": self.backend}
        with DDGS(timeout=int(self.timeout_s)) as d:
            if focus == "news":
                return d.news(query, **kwargs) or []
            return d.text(query, **kwargs) or []

    async def search(self, query: str, *, max_results: int, time_range: str | None, focus: str) -> list[SearchHit]:
        rows = await asyncio.to_thread(self._run, query, max_results, time_range, focus)
        out = []
        for i, r in enumerate(rows):
            url = r.get("href") or r.get("url") or r.get("link")
            if url:
                out.append(hit(url, r.get("title", ""), r.get("body") or r.get("excerpt", ""), self.name, i + 1,
                               r.get("date")))
        return out
