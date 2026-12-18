"""API-key search providers: Brave, Tavily, Exa, Serper, Jina. Each joins the router only when it has at least one
key, and rotates through a key pool (see keypool.py) when a key is rate-limited, rejected or out of credit."""

from __future__ import annotations

from ..models import SearchHit
from .base import hit, make_client
from .keypool import KeyPool, with_pool

_FRESH_BRAVE = {"day": "pd", "week": "pw", "month": "pm", "year": "py"}
_TBS = {"day": "qdr:d", "week": "qdr:w", "month": "qdr:m", "year": "qdr:y"}
_DAYS = {"day": 1, "week": 7, "month": 31, "year": 365}


class _Keyed:
    name = ""

    def __init__(self, keys: str | list[str] | None, timeout_s: float = 12):
        if isinstance(keys, str):
            keys = [k for k in keys.split(",") if k.strip()]
        self.pool = KeyPool(self.name, list(keys or []))
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return bool(self.pool)

    async def search(self, query, *, max_results, time_range, focus):
        return await with_pool(self.pool, lambda key: self._search(key, query, max_results, time_range, focus))


class BraveProvider(_Keyed):
    name = "brave"

    @staticmethod
    def parse(data: dict) -> list[SearchHit]:
        rows = (data.get("web") or {}).get("results", []) or (data.get("results") or [])
        return [hit(r["url"], r.get("title", ""), r.get("description", ""), "brave", i + 1,
                    r.get("page_age") or r.get("age")) for i, r in enumerate(rows) if r.get("url")]

    async def _search(self, key, query, max_results, time_range, focus):
        params = {"q": query, "count": min(max_results, 20)}
        if time_range in _FRESH_BRAVE:
            params["freshness"] = _FRESH_BRAVE[time_range]
        path = "news/search" if focus == "news" else "web/search"
        async with make_client(self.timeout_s) as c:
            r = await c.get(f"https://api.search.brave.com/res/v1/{path}", params=params,
                            headers={"X-Subscription-Token": key, "Accept": "application/json"})
            r.raise_for_status()
            return self.parse(r.json())


class TavilyProvider(_Keyed):
    name = "tavily"

    @staticmethod
    def parse(data: dict) -> list[SearchHit]:
        return [hit(r["url"], r.get("title", ""), r.get("content", ""), "tavily", i + 1, r.get("published_date"))
                for i, r in enumerate(data.get("results", [])) if r.get("url")]

    async def _search(self, key, query, max_results, time_range, focus):
        body = {"query": query, "max_results": min(max_results, 20), "search_depth": "basic",
                "topic": "news" if focus == "news" else "general"}
        if time_range:
            body["time_range"] = time_range
        async with make_client(self.timeout_s) as c:
            r = await c.post("https://api.tavily.com/search", json=body, headers={"Authorization": f"Bearer {key}"})
            r.raise_for_status()
            return self.parse(r.json())


class ExaProvider(_Keyed):
    name = "exa"

    @staticmethod
    def parse(data: dict) -> list[SearchHit]:
        return [hit(r["url"], r.get("title") or "", (r.get("text") or r.get("summary") or "")[:600], "exa", i + 1,
                    r.get("publishedDate")) for i, r in enumerate(data.get("results", [])) if r.get("url")]

    async def _search(self, key, query, max_results, time_range, focus):
        body = {"query": query, "numResults": min(max_results, 25), "type": "auto",
                "contents": {"text": {"maxCharacters": 600}}}
        if focus == "academic":
            body["category"] = "research paper"
        elif focus == "news":
            body["category"] = "news"
        if time_range in _DAYS:
            import datetime as dt
            since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=_DAYS[time_range])
            body["startPublishedDate"] = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        async with make_client(self.timeout_s) as c:
            r = await c.post("https://api.exa.ai/search", json=body, headers={"x-api-key": key})
            r.raise_for_status()
            return self.parse(r.json())


class SerperProvider(_Keyed):
    name = "serper"

    @staticmethod
    def parse(data: dict) -> list[SearchHit]:
        rows = data.get("organic") or data.get("news") or []
        return [hit(r["link"], r.get("title", ""), r.get("snippet", ""), "serper", i + 1, r.get("date"))
                for i, r in enumerate(rows) if r.get("link")]

    async def _search(self, key, query, max_results, time_range, focus):
        body = {"q": query, "num": min(max_results, 20)}
        if time_range in _TBS:
            body["tbs"] = _TBS[time_range]
        path = "news" if focus == "news" else "search"
        async with make_client(self.timeout_s) as c:
            r = await c.post(f"https://google.serper.dev/{path}", json=body, headers={"X-API-KEY": key})
            r.raise_for_status()
            return self.parse(r.json())


class JinaProvider(_Keyed):
    name = "jina"

    @staticmethod
    def parse(data: dict) -> list[SearchHit]:
        return [hit(r["url"], r.get("title", ""), r.get("description") or (r.get("content") or "")[:600], "jina",
                    i + 1, r.get("date")) for i, r in enumerate(data.get("data") or []) if r.get("url")]

    async def _search(self, key, query, max_results, time_range, focus):
        async with make_client(self.timeout_s) as c:
            r = await c.get("https://s.jina.ai/", params={"q": query},
                            headers={"Authorization": f"Bearer {key}", "Accept": "application/json",
                                     "X-Respond-With": "no-content"})
            r.raise_for_status()
            return self.parse(r.json())[:max_results]
