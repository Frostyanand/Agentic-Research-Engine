"""Self-hosted SearXNG metasearch (JSON API must be enabled: search.formats: [html, json])."""

from __future__ import annotations

from ..models import SearchHit
from .base import hit, make_client

_TR = {"day": "day", "week": "week", "month": "month", "year": "year"}
_CAT = {"news": "news", "academic": "science", "code": "it", "discussion": "social media"}


class SearxngProvider:
    name = "searxng"

    def __init__(self, base_url: str, timeout_s: float = 12):
        self.base_url = (base_url or "").rstrip("/")
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return bool(self.base_url)

    @staticmethod
    def parse(data: dict) -> list[SearchHit]:
        return [hit(r["url"], r.get("title", ""), r.get("content", ""), "searxng", i + 1, r.get("publishedDate"))
                for i, r in enumerate(data.get("results", [])) if r.get("url")]

    async def search(self, query: str, *, max_results: int, time_range: str | None, focus: str) -> list[SearchHit]:
        params = {"q": query, "format": "json"}
        if time_range in _TR:
            params["time_range"] = _TR[time_range]
        if focus in _CAT:
            params["categories"] = _CAT[focus]
        async with make_client(self.timeout_s) as c:
            r = await c.get(f"{self.base_url}/search", params=params)
            r.raise_for_status()
            return self.parse(r.json())[:max_results]
