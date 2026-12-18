"""Free, keyless metasearch via the `ddgs` library (Bing, Brave, DuckDuckGo, Google, Mojeek, Yandex, Wikipedia...)."""

from __future__ import annotations

import asyncio
import time

from ..models import SearchHit
from .base import TIME_RANGES, hit


_SEM = asyncio.Semaphore(3)  # ddgs scrapes public engines: keep concurrency polite to avoid rate limits


class DdgsProvider:
    name = "ddgs"

    def __init__(self, *, backend: str = "auto", region: str = "us-en", timeout_s: float = 12):
        self.backend = backend
        self.region = region
        self.timeout_s = timeout_s
        self.budget_s = max(20.0, timeout_s * 1.5)  # the router hedges around it anyway

    def available(self) -> bool:
        return True

    FALLBACK_CHAIN = ("google", "bing", "duckduckgo", "brave", "mojeek", "yahoo")

    def _call(self, query: str, max_results: int, time_range: str | None, focus: str, backend: str) -> list[dict]:
        from ddgs import DDGS

        kwargs = {"region": self.region, "safesearch": "moderate", "max_results": max_results,
                  "timelimit": TIME_RANGES.get(time_range or ""), "backend": backend}
        try:
            with DDGS(timeout=int(self.timeout_s)) as d:
                return (d.news(query, **kwargs) if focus == "news" else d.text(query, **kwargs)) or []
        except Exception as exc:
            if "no results" in str(exc).lower():
                return []
            raise

    def _run(self, query: str, max_results: int, time_range: str | None, focus: str) -> list[dict]:
        """`auto` first; if it returns too few results (engines throttle a busy IP), walk explicit backends and merge
        until we have enough. Failing backends answer in well under a second, so the chain is cheap."""
        try:
            rows = self._call(query, max_results, time_range, focus, self.backend)
        except Exception:
            if self.backend != "auto":
                raise
            rows = []  # one backend inside "auto" blew up (connect error / block): walk the explicit chain
        want = min(5, max_results)
        if len(rows) >= want or self.backend != "auto" or focus == "news":
            return rows
        seen = {r.get("href") or r.get("url") for r in rows}
        errors = 0
        chain_deadline = time.monotonic() + self.timeout_s  # the whole fallback walk is time-boxed
        for be in self.FALLBACK_CHAIN:
            if time.monotonic() > chain_deadline:
                break
            try:
                extra = self._call(query, max_results, time_range, focus, be)
            except Exception:
                errors += 1
                continue
            for r in extra:
                u = r.get("href") or r.get("url")
                if u and u not in seen:
                    seen.add(u)
                    rows.append(r)
            if len(rows) >= max_results:
                break
        if not rows and errors == len(self.FALLBACK_CHAIN):
            raise RuntimeError("all ddgs backends failed")
        return rows

    async def search(self, query: str, *, max_results: int, time_range: str | None, focus: str) -> list[SearchHit]:
        rows: list[dict] = []
        for attempt in range(2):
            try:
                async with _SEM:
                    rows = await asyncio.to_thread(self._run, query, max_results, time_range, focus)
                break
            except Exception:
                if attempt == 1:
                    raise
                await asyncio.sleep(2)
        out = []
        for i, r in enumerate(rows):
            url = r.get("href") or r.get("url") or r.get("link")
            if url:
                out.append(hit(url, r.get("title", ""), r.get("body") or r.get("excerpt", ""), self.name, i + 1,
                               r.get("date")))
        return out
