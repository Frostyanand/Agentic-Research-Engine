import time

import pytest

from research_engine.cache import Cache
from research_engine.config import load_settings
from research_engine.fetch.fetcher import Fetcher

pytestmark = pytest.mark.integration


@pytest.fixture
async def fetcher(tmp_path):
    f = Fetcher(load_settings({"fetch": {"timeout_s": 6, "browser_wait_ms": 1500}}), Cache(tmp_path / "c.db"))
    yield f
    await f.close()


async def test_article(fetcher, site):
    r = await fetcher.fetch(site.base + "/article")
    assert r.ok and r.via == "http" and "11.3 metres" in r.text and r.title == "Orbital Kittens Report"
    again = await fetcher.fetch(site.base + "/article")
    assert again.via == "cache"


async def test_js_page_rendered_by_browser(fetcher, site):
    r = await fetcher.fetch(site.base + "/js")
    assert r.ok, r.error
    assert r.via == "browser" and "HELIOTROPE" in r.text


async def test_pdf(fetcher, site):
    r = await fetcher.fetch(site.base + "/doc.pdf")
    assert r.ok and "4096 actuators" in r.text


async def test_robots_disallowed(fetcher, site):
    r = await fetcher.fetch(site.base + "/private/page")
    assert not r.ok and r.error == "robots_disallowed"


async def test_404(fetcher, site):
    r = await fetcher.fetch(site.base + "/nope", render="never")
    assert not r.ok and r.status == 404


async def test_huge_page_capped(fetcher, site):
    r = await fetcher.fetch(site.base + "/huge", render="never", max_chars=20000)
    assert r.ok and len(r.text) <= 20000


async def test_slow_drip_times_out(fetcher, site):
    t = time.monotonic()
    r = await fetcher.fetch(site.base + "/slow", render="never")
    assert not r.ok and time.monotonic() - t < 16


async def test_latin1(fetcher, site):
    r = await fetcher.fetch(site.base + "/latin1")
    assert r.ok and "café crème" in r.text


async def test_redirect_loop(fetcher, site):
    r = await fetcher.fetch(site.base + "/loop", render="never")
    assert not r.ok and r.error


async def test_binary_rejected(fetcher, site):
    r = await fetcher.fetch(site.base + "/binary", render="never")
    assert not r.ok and r.error == "unsupported_content_type"


async def test_fetch_many_concurrent(fetcher, site):
    rs = await fetcher.fetch_many([site.base + "/article", site.base + "/second", site.base + "/latin1"])
    assert all(r.ok for r in rs)


async def test_unresolvable_host(fetcher):
    r = await fetcher.fetch("http://no-such-host.invalid/x", render="never")
    assert not r.ok and r.error
