import time

import pytest

from research_engine.budget import Budget
from research_engine.cache import Cache
from research_engine.models import FetchResult, SearchHit, SearchResponse

pytestmark = pytest.mark.unit


def test_page_cache_roundtrip_and_ttl(tmp_path):
    c = Cache(tmp_path / "c.db")
    c.put_page(FetchResult(url="https://ex.com/a?utm_source=z", ok=True, text="hello", via="http"))
    got = c.get_page("https://ex.com/a", max_age_s=60)
    assert got and got.text == "hello" and got.via == "cache"
    time.sleep(0.05)
    assert c.get_page("https://ex.com/a", max_age_s=0.01) is None


def test_failed_page_not_cached(tmp_path):
    c = Cache(tmp_path / "c.db")
    c.put_page(FetchResult(url="https://ex.com/b", ok=False, error="x"))
    assert c.get_page("https://ex.com/b", 60) is None


def test_search_cache(tmp_path):
    c = Cache(tmp_path / "c.db")
    c.put_search("k", SearchResponse(query="q", hits=[SearchHit(url="https://a.com", title="A")]))
    got = c.get_search("k", 60)
    assert got.cached and got.hits[0].title == "A"


def test_budget():
    b = Budget(max_seconds=100, max_pages=2, max_llm_calls=5)
    assert not b.exhausted
    b.spend_page(2)
    assert b.exhausted and b.remaining_fraction == 0.0
