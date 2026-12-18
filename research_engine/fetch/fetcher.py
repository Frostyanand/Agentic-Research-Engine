"""Fetcher: cache -> robots -> fast HTTP -> (needs JS?) stealth browser -> extract. Concurrency-limited per domain."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict

from ..cache import Cache
from ..config import Settings
from ..extract.html import extract_html, needs_js
from ..extract.pdf import extract_pdf
from ..models import FetchResult
from ..textutil import domain_of
from .browser import BrowserPool, BrowserUnavailable
from .http import FetchError, HttpFetcher
from .robots import Robots

_BLOCKED_STATUS = {401, 403, 429, 503}


def _now() -> str:
    import datetime as dt

    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Fetcher:
    def __init__(self, settings: Settings, cache: Cache | None = None, http: HttpFetcher | None = None,
                 browser: BrowserPool | None = None):
        f = settings.fetch
        self.settings = settings
        self.cache = cache
        self.http = http or HttpFetcher(timeout_s=f.timeout_s, max_bytes=f.max_bytes, max_redirects=f.max_redirects)
        self.browser = browser or BrowserPool(concurrency=f.browser_concurrency, wait_ms=f.browser_wait_ms,
                                              idle_close_s=f.browser_idle_close_s)
        self.robots = Robots(self.http, agent=f.user_agent_name)
        self._global = asyncio.Semaphore(f.global_concurrency)
        self._domains: dict[str, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(f.per_domain_concurrency))

    def _finish(self, url: str, *, final_url: str, status: int, ctype: str, title: str, text: str,
                published: str | None, via: str, started: float, max_chars: int, links=None) -> FetchResult:
        text = text or ""
        ok = len(text.strip()) >= 40
        return FetchResult(url=url, final_url=final_url, ok=ok, status=status, content_type=ctype, title=title,
                           text=text[:max_chars], published=published, via=via,
                           error=None if ok else "empty_content", elapsed_ms=int((time.monotonic() - started) * 1000),
                           links=links or [])

    async def _render(self, url: str, started: float, max_chars: int) -> FetchResult:
        status, final_url, html = await self.browser.render(url)
        ex = extract_html(html, final_url)
        res = self._finish(url, final_url=final_url, status=status, ctype="text/html", title=ex.title, text=ex.text,
                           published=ex.published, via="browser", started=started, max_chars=max_chars, links=ex.links)
        if status >= 400:
            res.ok, res.error = False, f"http_{status}"
        return res

    async def _fetch_uncached(self, url: str, render: str, max_chars: int) -> FetchResult:
        started = time.monotonic()
        if self.settings.fetch.respect_robots and not await self.robots.allowed(url):
            return FetchResult(url=url, final_url=url, ok=False, error="robots_disallowed")
        if render == "always":
            try:
                return await self._render(url, started, max_chars)
            except BrowserUnavailable as exc:
                return FetchResult(url=url, final_url=url, ok=False, error=f"browser_unavailable: {exc}")
        try:
            raw = await self.http.get(url)
        except FetchError as exc:
            if render == "auto" and str(exc) not in ("too_many_redirects",):
                try:
                    return await self._render(url, started, max_chars)
                except Exception:
                    pass
            return FetchResult(url=url, final_url=url, ok=False, error=str(exc),
                               elapsed_ms=int((time.monotonic() - started) * 1000))
        if raw.status >= 400:
            if render == "auto" and raw.status in _BLOCKED_STATUS:
                try:
                    res = await self._render(url, started, max_chars)
                    if res.ok:
                        return res
                except Exception:
                    pass
            return FetchResult(url=url, final_url=raw.final_url, ok=False, status=raw.status,
                               content_type=raw.content_type, error=f"http_{raw.status}",
                               elapsed_ms=int((time.monotonic() - started) * 1000))
        if raw.is_pdf:
            try:
                title, text = await asyncio.to_thread(extract_pdf, raw.body, self.settings.fetch.pdf_max_pages)
            except Exception as exc:
                return FetchResult(url=url, final_url=raw.final_url, ok=False, status=raw.status, error=f"pdf: {exc}")
            return self._finish(url, final_url=raw.final_url, status=raw.status, ctype=raw.content_type, title=title,
                                text=text, published=None, via="http", started=started, max_chars=max_chars)
        if not (raw.is_html or raw.is_text):
            return FetchResult(url=url, final_url=raw.final_url, ok=False, status=raw.status,
                               content_type=raw.content_type, error="unsupported_content_type")
        body = raw.text()
        if raw.is_html:
            ex = await asyncio.to_thread(extract_html, body, raw.final_url)
            if render == "auto" and needs_js(body, ex.text):
                try:
                    res = await self._render(url, started, max_chars)
                    if res.ok and len(res.text) > len(ex.text):
                        return res
                except Exception:
                    pass
            return self._finish(url, final_url=raw.final_url, status=raw.status, ctype=raw.content_type, title=ex.title,
                                text=ex.text, published=ex.published, via="http", started=started, max_chars=max_chars,
                                links=ex.links)
        return self._finish(url, final_url=raw.final_url, status=raw.status, ctype=raw.content_type, title="",
                            text=body, published=None, via="http", started=started, max_chars=max_chars)

    async def fetch(self, url: str, *, render: str | None = None, max_chars: int | None = None,
                    use_cache: bool = True) -> FetchResult:
        render = render or self.settings.fetch.render
        max_chars = max_chars or self.settings.fetch.max_chars
        if use_cache and self.cache:
            cached = self.cache.get_page(url, self.settings.fetch.cache_ttl_s)
            if cached:
                cached.text = cached.text[:max_chars]
                return cached
        async with self._global, self._domains[domain_of(url)]:
            try:
                res = await self._fetch_uncached(url, render, max_chars)
            except Exception as exc:  # never let one page kill a research run
                res = FetchResult(url=url, final_url=url, ok=False, error=f"{type(exc).__name__}: {str(exc)[:160]}")
        if not res.fetched_at:
            res.fetched_at = _now()
        if self.cache and res.ok:
            self.cache.put_page(res)
        return res

    async def fetch_many(self, urls: list[str], **kw) -> list[FetchResult]:
        return list(await asyncio.gather(*(self.fetch(u, **kw) for u in urls)))

    async def close(self) -> None:
        await self.http.close()
        await self.browser.close()
