"""Real-internet + real-LLM tests. Run: RUN_TESTS.bat -m live   (needs network; LLM tests need Core or cloud-router)."""

import pytest

from research_engine.deps import Deps
from research_engine.llm.router import LLMUnavailable
from research_engine.research.orchestrator import deep_research
from research_engine.research.quick import build_context, quick_answer
from research_engine.textutil import domain_of

pytestmark = pytest.mark.live


@pytest.fixture
async def deps():
    d = Deps.create()
    yield d
    await d.close()


async def _need_llm(deps):
    try:
        await deps.llm.get("writer")
    except LLMUnavailable:
        pytest.skip("no LLM backend reachable (start Jarvis Core or cloud-router)")


async def test_live_search_ddgs(deps):
    r = await deps.search.search("python programming language", providers=["ddgs"])
    assert len(r.hits) >= 5, r.errors


async def test_live_search_all_available(deps):
    r = await deps.search.search("retrieval augmented generation")
    assert r.hits and len(r.providers_used) >= 2, r.errors


@pytest.mark.parametrize("url,needle", [
    ("https://en.wikipedia.org/wiki/Python_(programming_language)", "Guido"),
    ("https://www.python.org/downloads/", "Python 3."),
    ("https://arxiv.org/pdf/1706.03762", "attention"),
])
async def test_live_fetch(deps, url, needle):
    r = await deps.fetcher.fetch(url, use_cache=False)
    assert r.ok, r.error
    assert needle.lower() in r.text.lower()


async def test_live_browser_render(deps):
    r = await deps.fetcher.fetch("https://quotes.toscrape.com/js/", render="always", use_cache=False)
    assert r.ok and r.via == "browser" and "Einstein" in r.text


async def test_live_context_fresh(deps):
    p = await build_context("What is the latest stable version of Python?", deps=deps)
    assert len(p.chunks) >= 5
    assert len({domain_of(s.url) for s in p.sources}) >= 3


async def test_live_quick_answer(deps):
    await _need_llm(deps)
    a = await quick_answer("Who created the Python programming language?", deps=deps)
    assert "guido" in a.answer.lower()
    assert len(a.sources) >= 1 and a.citation_report["claims"] >= 1
    assert a.citation_report["support_rate"] >= 0.7


async def test_live_deep_research(deps):
    await _need_llm(deps)
    a = await deep_research("Compare SearXNG and the Brave Search API as web search backends for AI agents: "
                            "cost, privacy and self-hosting", deps=deps, depth="standard")
    assert len(a.sources) >= 5
    assert len({domain_of(s.url) for s in a.sources}) >= 3
    nums = {s.n for s in a.sources}
    import re
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", a.answer)}
    assert cited <= nums
    rep = a.citation_report
    assert rep["unsupported"] <= max(1, 0.2 * rep["claims"])
