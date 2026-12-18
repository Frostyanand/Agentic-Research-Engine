"""AI-native search APIs that work WITHOUT a key (free public tiers) and use a key pool when keys are configured:

- Parallel  (keyless: public Search MCP at search.parallel.ai/mcp; keyed: api.parallel.ai/v1/search)
- Keenable  (keyless: api.keenable.ai/v1/search/public; keyed: /v1/search with X-API-Key)

Both return page excerpts (often the relevant passage), which makes them strong evidence sources even before we
fetch the page. They spread load away from the scraped engines that throttle busy IPs."""

from __future__ import annotations

import json
import uuid

from ..models import SearchHit
from .base import hit, make_client
from .keypool import KeyPool, with_pool

_SESSION = f"jarvis-research-{uuid.uuid4().hex[:12]}"


class ParallelProvider:
    name = "parallel"

    def __init__(self, keys: list[str] | None = None, timeout_s: float = 20):
        self.pool = KeyPool(self.name, list(keys or []))
        self.timeout_s = timeout_s
        self.budget_s = max(25.0, timeout_s)

    def available(self) -> bool:
        return True

    @staticmethod
    def parse(data: dict) -> list[SearchHit]:
        out = []
        for i, r in enumerate(data.get("results") or []):
            if not r.get("url"):
                continue
            excerpts = r.get("excerpts") or []
            text = " … ".join(e for e in excerpts if isinstance(e, str))
            out.append(hit(r["url"], r.get("title") or r["url"], text[:1500], "parallel", i + 1, r.get("publish_date")))
        return out

    @staticmethod
    def unwrap_mcp(rpc: dict) -> dict:
        if rpc.get("error"):
            raise RuntimeError(f"parallel mcp: {str(rpc['error'].get('message', rpc['error']))[:200]}")
        res = rpc.get("result") or {}
        text = next((c.get("text") for c in res.get("content") or [] if c.get("type") == "text"), None)
        if res.get("isError") or not text:
            raise RuntimeError(f"parallel mcp: {(text or 'no content')[:200]}")
        return json.loads(text)

    async def _keyless(self, query: str, max_results: int) -> list[SearchHit]:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "web_search", "arguments": {"objective": query, "search_queries": [query],
                                                                "session_id": _SESSION}}}
        async with make_client(self.timeout_s) as c:
            r = await c.post("https://search.parallel.ai/mcp", json=body,
                             headers={"Accept": "application/json, text/event-stream"})
            r.raise_for_status()
            text = r.text
            if text.lstrip().startswith("event:") or "\ndata:" in text:  # SSE framing
                text = next(ln[5:].strip() for ln in text.splitlines() if ln.startswith("data:"))
            return self.parse(self.unwrap_mcp(json.loads(text)))[:max_results]

    async def _keyed(self, key: str, query: str, max_results: int) -> list[SearchHit]:
        body = {"objective": query, "search_queries": [query], "mode": "fast",
                "advanced_settings": {"max_results": max_results}}
        async with make_client(self.timeout_s) as c:
            r = await c.post("https://api.parallel.ai/v1/search", json=body, headers={"x-api-key": key})
            r.raise_for_status()
            return self.parse(r.json())[:max_results]

    async def search(self, query, *, max_results, time_range, focus):
        if self.pool:
            return await with_pool(self.pool, lambda key: self._keyed(key, query, max_results))
        return await self._keyless(query, max_results)


class KeenableProvider:
    name = "keenable"

    def __init__(self, keys: list[str] | None = None, timeout_s: float = 15):
        self.pool = KeyPool(self.name, list(keys or []))
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return True

    @staticmethod
    def parse(data: dict) -> list[SearchHit]:
        return [hit(r["url"], r.get("title") or r["url"], (r.get("snippet") or r.get("description") or "")[:1500],
                    "keenable", i + 1, r.get("published_at") or r.get("date"))
                for i, r in enumerate(data.get("results") or []) if r.get("url")]

    async def _call(self, key: str | None, query: str, max_results: int) -> list[SearchHit]:
        headers = {"X-Keenable-Title": "jarvis-research-engine"}
        if key:
            headers["X-API-Key"] = key
        url = "https://api.keenable.ai/v1/search" + ("" if key else "/public")
        async with make_client(self.timeout_s) as c:
            r = await c.post(url, json={"query": query, "max_results": max_results}, headers=headers)
            r.raise_for_status()
            return self.parse(r.json())[:max_results]

    async def search(self, query, *, max_results, time_range, focus):
        if self.pool:
            return await with_pool(self.pool, lambda key: self._call(key, query, max_results))
        return await self._call(None, query, max_results)
