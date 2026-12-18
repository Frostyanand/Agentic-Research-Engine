import pytest

from research_engine.cache import Cache
from research_engine.config import load_settings
from research_engine.models import SearchHit
from research_engine.search.router import SearchRouter, rrf_merge
from tests.fakes import FakeSearchProvider

pytestmark = pytest.mark.unit


def _settings(providers):
    return load_settings({"search": {"providers": providers}})


def test_rrf_merges_duplicates():
    a = [SearchHit(url="https://x.com/1", provider="a", providers=["a"]),
         SearchHit(url="https://y.com/2", provider="a", providers=["a"])]
    b = [SearchHit(url="https://x.com/1/?utm_source=t", provider="b", providers=["b"], snippet="s")]
    merged = rrf_merge([a, b])
    assert merged[0].url == "https://x.com/1" and merged[0].providers == ["a", "b"]
    assert merged[0].snippet == "s"
    assert merged[0].score > merged[1].score
    assert len(merged) == 2


async def test_router_merges_providers(tmp_path):
    p1 = FakeSearchProvider("p1", {"*": [("https://a.com", "A", "x"), ("https://b.com", "B", "y")]})
    p2 = FakeSearchProvider("p2", {"*": [("https://b.com", "B", "y")]})
    r = SearchRouter(_settings(["p1", "p2"]), Cache(tmp_path / "c.db"), {"p1": p1, "p2": p2})
    resp = await r.search("q")
    assert resp.hits[0].url == "https://b.com"
    assert set(resp.providers_used) == {"p1", "p2"} and not resp.errors


async def test_all_providers_fail_returns_errors():
    p1 = FakeSearchProvider("p1", fail=RuntimeError("rate limited"))
    p2 = FakeSearchProvider("p2", fail=TimeoutError())
    r = SearchRouter(_settings(["p1", "p2"]), None, {"p1": p1, "p2": p2})
    resp = await r.search("q")
    assert resp.hits == []
    assert set(resp.errors) == {"p1", "p2"} and "rate limited" in resp.errors["p1"]


async def test_one_provider_fails_others_used():
    ok = FakeSearchProvider("ok", {"*": [("https://a.com", "A", "")]})
    bad = FakeSearchProvider("bad", fail=RuntimeError("boom"))
    resp = await SearchRouter(_settings(["ok", "bad"]), None, {"ok": ok, "bad": bad}).search("q")
    assert len(resp.hits) == 1 and "bad" in resp.errors


async def test_cache_hit(tmp_path):
    p = FakeSearchProvider("p", {"*": [("https://a.com", "A", "")]})
    r = SearchRouter(_settings(["p"]), Cache(tmp_path / "c.db"), {"p": p})
    await r.search("same")
    second = await r.search("same")
    assert second.cached and len(p.calls) == 1


async def test_focus_adds_verticals():
    gen = FakeSearchProvider("p", {"*": []})
    gh = FakeSearchProvider("github", {"*": [("https://github.com/x/y", "x/y", "")]})
    r = SearchRouter(_settings(["p"]), None, {"p": gen, "github": gh})
    assert r.provider_names("code") == ["p", "github"]
    assert r.provider_names("web") == ["p"]


async def test_long_query_relaxed_when_no_results():
    p = FakeSearchProvider("p", lambda q: [] if len(q.split()) > 5 else [("https://a.com", "A", "")])
    r = SearchRouter(_settings(["p"]), None, {"p": p})
    resp = await r.search("Firecrawl self-hosted docker compose resource requirements cpu ram concurrency")
    assert len(resp.hits) == 1 and len(p.calls) == 2


async def test_degraded_result_not_cached(tmp_path):
    ok = FakeSearchProvider("ok", {"*": [("https://a.com", "A", "")]})
    bad = FakeSearchProvider("bad", fail=TimeoutError())
    r = SearchRouter(_settings(["ok", "bad"]), Cache(tmp_path / "c.db"), {"ok": ok, "bad": bad})
    await r.search("q")
    again = await r.search("q")
    assert not again.cached and len(ok.calls) == 2


async def test_hedged_fanout_cancels_slow_provider():
    import asyncio as aio
    import time as tm

    class Slow(FakeSearchProvider):
        async def search(self, query, **kw):
            await aio.sleep(30)
            return []

    fast = FakeSearchProvider("fast", {"*": [(f"https://a{i}.com", "A", "") for i in range(10)]})
    slow = Slow("slow")
    r = SearchRouter(load_settings({"search": {"providers": ["fast", "slow"], "quorum_hits": 8, "settle_s": 0.3}}),
                     None, {"fast": fast, "slow": slow})
    t = tm.monotonic()
    resp = await r.search("q")
    assert tm.monotonic() - t < 2 and len(resp.hits) == 10
    assert resp.errors == {"slow": "skipped_slow"} and "slow" in r.provider_names()  # no breaker strike
