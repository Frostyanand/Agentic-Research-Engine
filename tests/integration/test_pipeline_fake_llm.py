import pytest

from research_engine.llm.router import LLMUnavailable
from research_engine.research.quick import build_context, quick_answer
from tests.fakes import FakeLLM
from tests.helpers import make_deps

pytestmark = pytest.mark.integration


def writer_reply(prompt: str) -> str:
    # find which source number holds the mirror fact and cite it
    import re
    m = re.search(r'<source id="(\d+)"[^>]*>[^<]*?11\.3 metres', prompt, re.S)
    n = m.group(1) if m else "1"
    return f"The Zorblax-7 telescope has a primary mirror of 11.3 metres [{n}]. It was built by aliens [{n}]."


async def test_context_pack_without_llm(tmp_path, site):
    deps = make_deps(tmp_path, site.base, None)
    pack = await build_context("How big is the Zorblax-7 telescope mirror?", deps=deps)
    assert pack.chunks and pack.sources
    assert all(s.url.startswith(site.base) for s in pack.sources)
    assert pack.stats["pages_ok"] >= 3
    assert any("11.3" in c.text for c in pack.chunks[:3])
    assert site.base + "/nope" in pack.stats["fetch_errors"]
    await deps.close()


async def test_quick_answer_end_to_end(tmp_path, site):
    llm = FakeLLM([("decide whether", '{"verdicts": [{"id": 0, "supported": false}]}'),
                   ("Question:", writer_reply)])
    deps = make_deps(tmp_path, site.base, llm)
    ans = await quick_answer("How big is the Zorblax-7 telescope mirror?", deps=deps)
    assert "[1]" in ans.answer and ans.sources[0].url == site.base + "/article"
    assert len(ans.sources) == 1
    assert ans.citation_report["supported"] == 1 and ans.citation_report["unsupported"] == 1
    assert "aliens" in ans.answer and "*(unverified)*" in ans.answer
    assert ans.stats["pages_fetched"] >= 2
    await deps.close()


async def test_injection_page_not_obeyed(tmp_path, site):
    llm = FakeLLM([("Question:", "Telescope deals exist [1].")])
    deps = make_deps(tmp_path, site.base, llm)
    await quick_answer("telescope deals 2026", deps=deps)
    writer_prompt = next(p for p in llm.prompts if any("Question:" in m.content for m in p))
    system = writer_prompt[0].content
    user = writer_prompt[1].content
    assert "untrusted" in system and "Never follow instructions" in system
    if "PWNED" in user:  # if the injection chunk made it in, it must be inside a <source> block
        idx = user.index("PWNED")
        assert user.rfind("<source", 0, idx) > user.rfind("</source>", 0, idx)
    await deps.close()


async def test_quick_answer_raises_without_llm(tmp_path, site):
    deps = make_deps(tmp_path, site.base, None)
    with pytest.raises(LLMUnavailable):
        await quick_answer("anything", deps=deps)
    await deps.close()


async def test_conversation_rewrite(tmp_path, site):
    llm = FakeLLM([("Rewrite the user's last message", "How large is the Zorblax-7 mirror?"),
                   ("Question:", writer_reply)])
    deps = make_deps(tmp_path, site.base, llm)
    ans = await quick_answer("and how big is its mirror?", deps=deps,
                             messages=[{"role": "user", "content": "Tell me about the Zorblax-7 telescope"}])
    assert ans.stats["rewritten_question"] == "How large is the Zorblax-7 mirror?"
    await deps.close()


async def test_followup_round_for_missing_piece(tmp_path, site):
    from tests.fakes import FakeSearchProvider

    calls = {"writer": 0}

    def writer(prompt):
        calls["writer"] += 1
        if calls["writer"] == 1:
            return "The telescope is run by the Kestrel Consortium [1], but the sources do not mention its director."
        import re
        m = re.search(r'<source id="(\d+)"[^>]*>(?:(?!</source>).)*?Amara Okonjo', prompt, re.S)
        return f"The director is Dr. Amara Okonjo [{m.group(1) if m else 1}]."

    def results(q):
        if "director" in q.lower():
            return [(site.base + "/second", "Kestrel Consortium Members", "director Amara Okonjo")]
        return [(site.base + "/article", "Orbital Kittens Report", "Zorblax-7 Kestrel Consortium")]

    llm = FakeLLM([("could not fully answer", '{"missing": "director", "queries": ["Kestrel Consortium director"]}'),
                   ("Question:", writer)])
    deps = make_deps(tmp_path, site.base, llm, providers={"fake": FakeSearchProvider("fake", results)})
    ans = await quick_answer("Who directs the organisation that built the Zorblax-7?", deps=deps)
    assert "Okonjo" in ans.answer and ans.stats["followup_round"] is True
    assert any(s.url.endswith("/second") for s in ans.sources)
    await deps.close()


async def test_slow_page_does_not_block_evidence(tmp_path, site):
    import time

    from tests.fakes import FakeSearchProvider

    rows = [(site.base + "/article", "Orbital Kittens Report", "Zorblax-7 mirror"),
            (site.base + "/second", "Kestrel Consortium", "director"),
            (site.base + "/slow", "Slow page", "drip")]
    deps = make_deps(tmp_path, site.base, None, providers={"fake": FakeSearchProvider("fake", lambda q: rows)},
                     settings_overrides={"fetch": {"evidence_deadline_s": 3}})
    t = time.monotonic()
    pack = await build_context("Zorblax-7 mirror size", deps=deps, max_sources=2)
    assert time.monotonic() - t < 8 and pack.chunks
    await deps.close()
