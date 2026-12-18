"""robots.txt checks, cached per host; fails open when robots.txt is unreachable."""

from __future__ import annotations

import asyncio
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser


class Robots:
    def __init__(self, http, agent: str = "JarvisResearchBot", ttl_s: float = 86400):
        self.http = http
        self.agent = agent
        self.ttl_s = ttl_s
        self._cache: dict[str, tuple[float, RobotFileParser | None]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _parser(self, base: str) -> RobotFileParser | None:
        hit = self._cache.get(base)
        if hit and time.monotonic() - hit[0] < self.ttl_s:
            return hit[1]
        lock = self._locks.setdefault(base, asyncio.Lock())
        async with lock:
            hit = self._cache.get(base)
            if hit and time.monotonic() - hit[0] < self.ttl_s:
                return hit[1]
            parser: RobotFileParser | None = None
            try:
                status, text = await self.http.get_text(base + "/robots.txt")
                if status == 200 and len(text) < 500_000:
                    parser = RobotFileParser()
                    parser.parse(text.splitlines())
                elif status in (401, 403):
                    parser = None  # treat auth-protected robots as "unknown" -> allow
            except Exception:
                parser = None
            self._cache[base] = (time.monotonic(), parser)
            return parser

    async def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        if not parts.scheme or not parts.netloc:
            return False
        parser = await self._parser(f"{parts.scheme}://{parts.netloc}")
        if parser is None:
            return True
        return parser.can_fetch(self.agent, url)
