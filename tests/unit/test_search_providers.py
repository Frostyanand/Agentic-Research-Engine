import json
from pathlib import Path

import httpx
import pytest
import respx

from research_engine.search.keyed import BraveProvider, ExaProvider, JinaProvider, SerperProvider, TavilyProvider
from research_engine.search.searxng import SearxngProvider
from research_engine.search.verticals import ArxivProvider, GithubProvider, HackerNewsProvider, WikipediaProvider

pytestmark = pytest.mark.unit
FX = Path(__file__).parent.parent / "fixtures" / "search"


def load(name):
    return json.loads((FX / name).read_text())


def test_parsers():
    assert BraveProvider.parse(load("brave.json"))[0].published == "2026-11-02T00:00:00"
    assert TavilyProvider.parse(load("tavily.json"))[0].snippet == "alpha content"
    assert ExaProvider.parse(load("exa.json"))[0].url == "https://arxiv.org/abs/1"
    assert SerperProvider.parse(load("serper.json"))[0].url == "https://b.com/y"
    sx = SearxngProvider.parse(load("searxng.json"))
    assert len(sx) == 1 and sx[0].title == "C"
    assert JinaProvider.parse(load("jina.json"))[0].snippet == "delta"
    wk = WikipediaProvider().parse(load("wikipedia.json"))[0]
    assert wk.url == "https://en.wikipedia.org/wiki/Python_(programming_language)" and "<span" not in wk.snippet
    assert wk.published is None  # last-edit timestamps must not count as publication dates
    assert GithubProvider().parse(load("github.json"))[0].title == "unclecode/crawl4ai"
    hn = HackerNewsProvider().parse(load("hn.json"))[0]
    assert hn.url == "https://news.ycombinator.com/item?id=42" and hn.snippet == "hello"
    ax = ArxivProvider().parse((FX / "arxiv.xml").read_text())[0]
    assert ax.title == "Deep Research Agents" and ax.url.startswith("https://")


def test_keyed_unavailable_without_key():
    for cls in (BraveProvider, TavilyProvider, ExaProvider, SerperProvider, JinaProvider):
        assert not cls("").available()
        assert cls("k").available()
    assert not SearxngProvider("").available()


@respx.mock
async def test_brave_http_call_sends_key_and_freshness():
    route = respx.get("https://api.search.brave.com/res/v1/web/search").mock(
        return_value=httpx.Response(200, json=load("brave.json")))
    hits = await BraveProvider("KEY").search("python", max_results=5, time_range="week", focus="web")
    assert len(hits) == 2
    req = route.calls.last.request
    assert req.headers["X-Subscription-Token"] == "KEY" and "freshness=pw" in str(req.url)


@respx.mock
async def test_tavily_and_searxng_http():
    respx.post("https://api.tavily.com/search").mock(return_value=httpx.Response(200, json=load("tavily.json")))
    respx.get("http://sx.local/search").mock(return_value=httpx.Response(200, json=load("searxng.json")))
    assert (await TavilyProvider("k").search("q", max_results=5, time_range=None, focus="news"))[0].url == "https://a.com/x"
    assert (await SearxngProvider("http://sx.local").search("q", max_results=5, time_range="day", focus="web"))


def test_ddgs_fallback_chain(monkeypatch):
    from research_engine.search.ddgs_provider import DdgsProvider

    p = DdgsProvider()
    calls = []

    def fake_call(query, max_results, time_range, focus, backend):
        calls.append(backend)
        if backend == "auto":
            return [{"href": "https://a.com", "title": "A"}]
        if backend == "duckduckgo":
            raise RuntimeError("blocked")
        return [{"href": f"https://{backend}.com/{i}", "title": backend} for i in range(4)]

    monkeypatch.setattr(p, "_call", fake_call)
    rows = p._run("q", 8, None, "web")
    assert calls[:3] == ["auto", "duckduckgo", "brave"] and len(rows) >= 8
    assert len({r["href"] for r in rows}) == len(rows)


def test_ddgs_auto_exception_falls_through(monkeypatch):
    from research_engine.search.ddgs_provider import DdgsProvider

    p = DdgsProvider()

    def fake_call(query, max_results, time_range, focus, backend):
        if backend == "auto":
            raise RuntimeError("ConnectError startpage")
        return [{"href": f"https://{backend}.com", "title": backend}]

    monkeypatch.setattr(p, "_call", fake_call)
    assert len(p._run("q", 5, None, "web")) == 5
