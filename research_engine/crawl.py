"""Bounded best-first site crawl (same domain by default), for reading docs sites / multi-page sources."""

from __future__ import annotations

import asyncio
import re
from collections import deque

from .models import FetchResult
from .textutil import domain_of, normalize_url, tokenize

_SKIP = re.compile(r"\.(png|jpe?g|gif|svg|webp|ico|css|js|zip|gz|tar|exe|msi|dmg|mp4|mp3|woff2?)(\?|$)", re.I)


async def crawl(fetcher, start_url: str, *, max_pages: int = 20, max_depth: int = 2, same_domain: bool = True,
                include: list[str] | None = None, query: str | None = None, concurrency: int = 4) -> list[FetchResult]:
    max_pages = max(1, min(max_pages, 200))
    pats = [re.compile(p) for p in (include or [])]
    q = set(tokenize(query or ""))
    root = domain_of(start_url)
    seen = {normalize_url(start_url)}
    frontier: deque[tuple[str, int]] = deque([(start_url, 0)])
    pages: list[FetchResult] = []
    while frontier and len(pages) < max_pages:
        batch = [frontier.popleft() for _ in range(min(concurrency, len(frontier), max_pages - len(pages)))]
        results = await asyncio.gather(*(fetcher.fetch(u) for u, _ in batch))
        next_links: list[tuple[float, str, int]] = []
        for (_url, depth), res in zip(batch, results):
            pages.append(res)
            if not res.ok or depth >= max_depth:
                continue
            for link in res.links:
                n = normalize_url(link)
                if n in seen or _SKIP.search(link):
                    continue
                if same_domain and domain_of(link) != root:
                    continue
                if pats and not any(p.search(link) for p in pats):
                    continue
                seen.add(n)
                score = len(q & set(tokenize(link.replace("/", " ").replace("-", " ")))) if q else 0
                next_links.append((score, link, depth + 1))
        next_links.sort(key=lambda x: -x[0])
        frontier.extend((u, d) for _, u, d in next_links)
    return pages
