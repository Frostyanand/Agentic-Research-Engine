"""Keyless vertical sources for focus modes: Wikipedia, arXiv, GitHub, Hacker News."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ..models import SearchHit
from .base import hit, make_client

_TAG = re.compile(r"<[^>]+>")


class WikipediaProvider:
    name = "wikipedia"

    def __init__(self, lang: str = "en", timeout_s: float = 12):
        self.lang = lang
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return True

    def parse(self, data: dict) -> list[SearchHit]:
        rows = (data.get("query") or {}).get("search", [])
        return [hit(f"https://{self.lang}.wikipedia.org/wiki/{r['title'].replace(' ', '_')}", r["title"],
                    _TAG.sub("", r.get("snippet", "")), self.name, i + 1, None)  # timestamp = last edit, not a
                for i, r in enumerate(rows)]                                     # publication date: never boost it

    async def search(self, query, *, max_results, time_range, focus):
        params = {"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": max_results}
        async with make_client(self.timeout_s) as c:
            r = await c.get(f"https://{self.lang}.wikipedia.org/w/api.php", params=params)
            r.raise_for_status()
            return self.parse(r.json())


class ArxivProvider:
    name = "arxiv"
    _NS = {"a": "http://www.w3.org/2005/Atom"}

    def __init__(self, timeout_s: float = 12):
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return True

    def parse(self, xml_text: str) -> list[SearchHit]:
        root = ET.fromstring(xml_text)
        out = []
        for i, e in enumerate(root.findall("a:entry", self._NS)):
            url = (e.findtext("a:id", "", self._NS) or "").strip()
            title = " ".join((e.findtext("a:title", "", self._NS) or "").split())
            summary = " ".join((e.findtext("a:summary", "", self._NS) or "").split())
            if url:
                out.append(hit(url.replace("http://", "https://"), title, summary, self.name, i + 1,
                               e.findtext("a:published", None, self._NS)))
        return out

    async def search(self, query, *, max_results, time_range, focus):
        params = {"search_query": f"all:{query}", "start": 0, "max_results": max_results, "sortBy": "relevance"}
        async with make_client(self.timeout_s) as c:
            r = await c.get("https://export.arxiv.org/api/query", params=params)
            r.raise_for_status()
            return self.parse(r.text)


class GithubProvider:
    name = "github"

    def __init__(self, token: str = "", timeout_s: float = 12):
        self.token = token
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return True

    def parse(self, data: dict) -> list[SearchHit]:
        return [hit(r["html_url"], r.get("full_name", ""), r.get("description") or "", self.name, i + 1,
                    r.get("pushed_at")) for i, r in enumerate(data.get("items", [])) if r.get("html_url")]

    async def search(self, query, *, max_results, time_range, focus):
        headers = {"Accept": "application/vnd.github+json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        async with make_client(self.timeout_s) as c:
            r = await c.get("https://api.github.com/search/repositories", headers=headers,
                            params={"q": query, "per_page": max_results, "sort": "stars"})
            r.raise_for_status()
            return self.parse(r.json())


class HackerNewsProvider:
    name = "hackernews"

    def __init__(self, timeout_s: float = 12):
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return True

    def parse(self, data: dict) -> list[SearchHit]:
        out = []
        for i, h in enumerate(data.get("hits", [])):
            url = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}"
            out.append(hit(url, h.get("title") or h.get("story_title") or "", _TAG.sub("", h.get("story_text") or "")[:600],
                           self.name, i + 1, h.get("created_at")))
        return out

    async def search(self, query, *, max_results, time_range, focus):
        async with make_client(self.timeout_s) as c:
            r = await c.get("https://hn.algolia.com/api/v1/search",
                            params={"query": query, "tags": "story", "hitsPerPage": max_results})
            r.raise_for_status()
            return self.parse(r.json())
