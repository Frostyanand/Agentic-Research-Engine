"""Stealth headless Chromium (patchright) for JS-rendered pages. Lazy start, shared context, idle auto-close."""

from __future__ import annotations

import asyncio
import logging
import os
import time

from ..paths import MODULE_DIR

if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH") and (MODULE_DIR / ".browsers").is_dir():
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(MODULE_DIR / ".browsers")

log = logging.getLogger(__name__)
_BLOCK = {"image", "media", "font"}


class BrowserUnavailable(Exception):
    pass


class BrowserPool:
    def __init__(self, *, concurrency: int = 3, wait_ms: int = 8000, idle_close_s: float = 120, timeout_s: float = 25):
        self.concurrency = concurrency
        self.wait_ms = wait_ms
        self.idle_close_s = idle_close_s
        self.timeout_s = timeout_s
        self._pw = None
        self._browser = None
        self._context = None
        self._sem = asyncio.Semaphore(concurrency)
        self._lock = asyncio.Lock()
        self._last_used = 0.0
        self._reaper: asyncio.Task | None = None
        self.failed_reason: str | None = None

    @property
    def state(self) -> str:
        if self.failed_reason:
            return "unavailable"
        return "ready" if self._browser else "idle"

    async def _ensure(self) -> None:
        async with self._lock:
            if self._context:
                return
            if self.failed_reason:
                raise BrowserUnavailable(self.failed_reason)
            try:
                from patchright.async_api import async_playwright

                self._pw = await async_playwright().start()
                self._browser = await self._pw.chromium.launch(headless=True)
                self._context = await self._browser.new_context(
                    locale="en-US", viewport={"width": 1366, "height": 900}, java_script_enabled=True)
                await self._context.route("**/*", self._route)
            except Exception as exc:
                self.failed_reason = f"{type(exc).__name__}: {str(exc)[:200]}"
                log.warning("browser unavailable: %s", self.failed_reason)
                await self._shutdown()
                raise BrowserUnavailable(self.failed_reason) from exc
            if self._reaper is None or self._reaper.done():
                self._reaper = asyncio.create_task(self._reap())

    @staticmethod
    async def _route(route):
        if route.request.resource_type in _BLOCK:
            await route.abort()
        else:
            await route.continue_()

    async def _reap(self) -> None:
        while True:
            await asyncio.sleep(15)
            if self._context and self._sem._value == self.concurrency and \
                    time.monotonic() - self._last_used > self.idle_close_s:
                async with self._lock:
                    await self._shutdown()
                return

    async def render(self, url: str) -> tuple[int, str, str]:
        """Return (status, final_url, html)."""
        await self._ensure()
        async with self._sem:
            self._last_used = time.monotonic()
            page = await self._context.new_page()
            try:
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_s * 1000)
                try:
                    await page.wait_for_load_state("networkidle", timeout=self.wait_ms)
                except Exception:
                    pass
                html = await page.content()
                return (resp.status if resp else 0), page.url, html
            finally:
                await page.close()
                self._last_used = time.monotonic()

    async def _shutdown(self) -> None:
        for obj, meth in ((self._context, "close"), (self._browser, "close"), (self._pw, "stop")):
            if obj is not None:
                try:
                    await getattr(obj, meth)()
                except Exception:
                    pass
        self._context = self._browser = self._pw = None

    async def close(self) -> None:
        if self._reaper:
            self._reaper.cancel()
        async with self._lock:
            await self._shutdown()
