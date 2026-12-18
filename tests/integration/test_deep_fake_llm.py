import json
import re

import pytest

from research_engine.research.orchestrator import deep_research
from tests.fakes import FakeLLM
from tests.helpers import make_deps

pytestmark = pytest.mark.integration

PLAN = json.dumps({"sub_questions": [
    {"question": "What are the Zorblax-7 telescope specifications?", "queries": ["Zorblax-7 telescope mirror"]},
    {"question": "Who runs the Kestrel Consortium?", "queries": ["Kestrel Consortium director members"]}],
    "outline": ["Telescope", "Consortium"], "time_sensitive": False})


def notes_reply(prompt: str) -> str:
    notes = []
    for m in re.finditer(r'<source id="(\d+)"[^>]*>(.*?)</source>', prompt, re.S):
        n, body = int(m.group(1)), m.group(2)
        if "11.3 metres" in body:
            notes.append({"claim": "Zorblax-7 has an 11.3 metre primary mirror", "sources": [n]})
        if "Amara Okonjo" in body:
            notes.append({"claim": "The consortium director is Dr. Amara Okonjo", "sources": [n]})
    return json.dumps({"notes": notes, "answered": True, "missing": [], "followup_queries": []})


def writer_reply(prompt: str) -> str:
    def num(fact):
        m = re.search(r'<source id="(\d+)"[^>]*>(?:(?!</source>).)*?' + re.escape(fact), prompt, re.S)
        return m.group(1) if m else "1"
    return (f"## Telescope\nThe Zorblax-7 has a primary mirror of 11.3 metres [{num('11.3 metres')}].\n"
            f"## Consortium\nThe Kestrel Consortium director is Dr. Amara Okonjo [{num('Amara Okonjo')}].")


def llm():
    return FakeLLM([("plan web research", PLAN), ("Extract the facts", notes_reply),
                    ("Judge whether these findings", '{"complete": true, "gaps": []}'),
                    ("Question:", writer_reply)])


async def test_deep_research_covers_both_subquestions(tmp_path, site):
    deps = make_deps(tmp_path, site.base, llm())
    events = []
    ans = await deep_research("Compare the Zorblax-7 telescope and its consortium leadership", deps=deps,
                              depth="standard", emit=lambda t, m="", d=None: events.append(t))
    urls = {s.url for s in ans.sources}
    assert site.base + "/article" in urls and site.base + "/second" in urls
    assert ans.mode == "deep" and len(ans.stats["sub_questions"]) == 2
    assert ans.citation_report["supported"] == 2
    for t in ("plan", "search", "fetch", "notes", "write", "verify", "done"):
        assert t in events
    await deps.close()


async def test_budget_exhaustion_beast_mode(tmp_path, site):
    deps = make_deps(tmp_path, site.base, llm())
    ans = await deep_research("Compare the Zorblax-7 telescope and its consortium leadership", deps=deps,
                              depth="standard", max_pages=1)
    assert "budget_exhausted" in ans.warnings
    assert ans.answer  # still writes an answer with what it had
    await deps.close()


async def test_all_search_fails_partial_report(tmp_path, site):
    from tests.fakes import FakeSearchProvider

    deps = make_deps(tmp_path, site.base, llm(), providers={"fake": FakeSearchProvider("fake", fail=RuntimeError("429"))})
    ans = await deep_research("Compare the Zorblax-7 telescope and its consortium leadership", deps=deps, depth="standard")
    assert ans.sources == [] and "no_citations" in ans.warnings
    await deps.close()
