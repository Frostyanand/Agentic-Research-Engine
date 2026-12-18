"""Free, keyless metasearch via the `ddgs` library (Bing, Brave, DuckDuckGo, Google, Mojeek, Yandex, Wikipedia...)."""

from __future__ import annotations

import asyncio

from ..models import SearchHit
from .base import TIME_RANGES, hit


_SEM = asyncio.Semaphore(3)  # ddgs scrapes public engines: keep concurrency polite to avoid rate limits


class DdgsProvider:
    name = "ddgs"

    def __init__(self, *, backend: str = "auto", region: str = "us-en", timeout_s: float = 12):
        self.backend = backend
        self.region = region
        self.timeout_s = timeout_s
        self.budget_s = max(35.0, timeout_s * 3)  # room for its own retries with backoff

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
        rows: list[dict] = []
        for attempt in range(3):
            try:
                async with _SEM:
                    rows = await asyncio.to_thread(self._run, query, max_results, time_range, focus)
                break
            except Exception as exc:
                if "no results" in str(exc).lower() or attempt == 2:
                    if "no results" in str(exc).lower():
                        return []
                    raise
                await asyncio.sleep(1.5 * (attempt + 1))
        out = []
        for i, r in enumerate(rows):
            url = r.get("href") or r.get("url") or r.get("link")
            if url:
                out.append(hit(url, r.get("title", ""), r.get("body") or r.get("excerpt", ""), self.name, i + 1,
                               r.get("date")))
        return out
