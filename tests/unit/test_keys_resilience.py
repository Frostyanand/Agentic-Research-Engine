import asyncio
import time

import httpx
import pytest
import respx

from research_engine import config
from research_engine.config import load_settings
from research_engine.search.ai_search import KeenableProvider, ParallelProvider
from research_engine.search.keyed import BraveProvider
from research_engine.search.keypool import AllKeysCoolingDown, KeyPool
from research_engine.search.router import SearchRouter
from tests.fakes import FakeSearchProvider

pytestmark = pytest.mark.unit


def test_keys_file_arrays_and_env_merge(tmp_path, monkeypatch):
    f = tmp_path / "workspace" / "keys.toml"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('[keys]\nbrave = ["b1", "b2"]\ntavily = "t1, t2"\n', encoding="utf-8")
    monkeypatch.setenv("BRAVE_API_KEYS", "b3,b1")
    s = load_settings()
    assert s.keys["brave"] == ["b1", "b2", "b3", "b1"] or s.keys["brave"][:3] == ["b1", "b2", "b3"]
    assert s.keys["tavily"] == ["t1", "t2"]
    assert s.redacted()["keys"]["tavily"] == "2 key(s)"
    assert "b1" not in str(s.redacted())


def test_keypool_round_robin_and_cooldown():
    p = KeyPool("x", ["a", "b", "a", ""])
    assert len(p) == 2
    assert [p.acquire(), p.acquire(), p.acquire()] == ["a", "b", "a"]
    p.report("a", 429, retry_after=30)
    assert p.acquire() == "b" and p.acquire() == "b"
    p.report("b", 401)
    with pytest.raises(AllKeysCoolingDown):
        p.acquire()
    assert {s["reason"] for s in p.status()} == {"rate_limited", "rejected"}


@respx.mock
async def test_keyed_provider_fails_over_to_next_key():
    seen = []

    def responder(request):
        key = request.headers["X-Subscription-Token"]
        seen.append(key)
        if key == "k1":
            return httpx.Response(429, headers={"retry-after": "120"})
        return httpx.Response(200, json={"web": {"results": [{"url": "https://ok.com", "title": "ok"}]}})

    respx.get("https://api.search.brave.com/res/v1/web/search").mock(side_effect=responder)
    prov = BraveProvider(["k1", "k2"])
    hits = await prov.search("q", max_results=5, time_range=None, focus="web")
    assert hits[0].url == "https://ok.com" and seen == ["k1", "k2"]
    hits = await prov.search("q", max_results=5, time_range=None, focus="web")
    assert seen[-1] == "k2"  # k1 is still cooling down


async def test_circuit_breaker_skips_failing_provider():
    bad = FakeSearchProvider("bad", fail=RuntimeError("throttled"))
    ok = FakeSearchProvider("ok", {"*": [("https://a.com", "A", "")]})
    r = SearchRouter(load_settings({"search": {"providers": ["bad", "ok"], "breaker_failures": 2}}), None,
                     {"bad": bad, "ok": ok})
    for i in range(2):
        await r.search(f"q{i}")
    assert "bad" not in r.provider_names()
    await r.search("q3")
    assert len(bad.calls) == 2 and r.health()["bad"]["breaker_open_s"] > 0


async def test_pacing_spaces_calls():
    p = FakeSearchProvider("p", {"*": [("https://a.com", "A", "")]})
    r = SearchRouter(load_settings({"search": {"providers": ["p"], "min_interval_s": {"p": 0.2}}}), None, {"p": p})
    t = time.monotonic()
    await asyncio.gather(*(r.search(f"q{i}") for i in range(3)))
    assert time.monotonic() - t >= 0.39


def test_parallel_and_keenable_parsers():
    hits = ParallelProvider.parse({"results": [{"url": "https://x.com", "title": "X", "publish_date": "2026-12-08",
                                                "excerpts": ["a", "b"]}]})
    assert hits[0].snippet == "a … b" and hits[0].published == "2026-12-08"
    rpc = {"result": {"content": [{"type": "text", "text": '{"results": [{"url": "https://y.com"}]}'}]}}
    assert ParallelProvider.unwrap_mcp(rpc)["results"][0]["url"] == "https://y.com"
    with pytest.raises(RuntimeError):
        ParallelProvider.unwrap_mcp({"error": {"message": "rate limit"}})
    k = KeenableProvider.parse({"results": [{"url": "https://z.com", "title": "Z", "snippet": "s"}]})
    assert k[0].snippet == "s"


@respx.mock
async def test_keenable_keyless_vs_keyed_endpoint():
    pub = respx.post("https://api.keenable.ai/v1/search/public").mock(
        return_value=httpx.Response(200, json={"results": [{"url": "https://p.com"}]}))
    keyed = respx.post("https://api.keenable.ai/v1/search").mock(
        return_value=httpx.Response(200, json={"results": [{"url": "https://k.com"}]}))
    assert (await KeenableProvider().search("q", max_results=3, time_range=None, focus="web"))[0].url == "https://p.com"
    assert (await KeenableProvider(["K"]).search("q", max_results=3, time_range=None, focus="web"))[0].url == \
        "https://k.com"
    assert keyed.calls.last.request.headers["X-API-Key"] == "K" and pub.called


def test_keys_example_is_valid_toml():
    import tomllib

    data = tomllib.loads((config.paths.MODULE_DIR / "keys.example.toml").read_text(encoding="utf-8"))
    assert all(isinstance(v, list) for v in data["keys"].values())
