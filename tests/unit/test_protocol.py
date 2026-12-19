import asyncio

import pytest

from research_engine.config import load_settings
from research_engine.llm.router import LLMRouter
from research_engine.models import Answer, Chunk
from research_engine.research.orchestrator import deps_for, plan_from_dict
from research_engine.research.reverify import MARK, find_flagged, reverify_claims

pytestmark = pytest.mark.unit


class Stub:
    def __init__(self, name):
        self.name = name

    async def healthy(self):
        return True

    async def complete(self, messages, **kw):
        return self.name

    async def close(self):
        return None


async def test_profile_hybrid_routes_workers_local_and_planner_cloud():
    from dataclasses import dataclass

    s = load_settings()
    router = LLMRouter(s, {"local": Stub("local"), "cloud": Stub("cloud")})

    @dataclass
    class D:
        settings: object
        llm: object

    d = deps_for(D(s, router), "hybrid")
    assert (await d.llm.get("planner")).name == "cloud" and (await d.llm.get("writer")).name == "cloud"
    assert (await d.llm.get("worker")).name == "local" and (await d.llm.get("verifier")).name == "local"
    base = deps_for(D(s, router), None)  # default profile leaves the router alone
    assert (await base.llm.get("worker")).name == "cloud"
    assert (await router.get("worker")).name == "cloud"  # deriving never mutates the shared router
    with pytest.raises(ValueError):
        deps_for(D(s, router), "nope")


def test_plan_from_dict_accepts_strings_and_dicts():
    p = plan_from_dict(["What is X?", {"question": "Who makes Y?", "queries": ["y maker"], "focus": "news"}], "q")
    assert [s.question for s in p.sub_questions] == ["What is X?", "Who makes Y?"]
    assert p.sub_questions[1].queries == ["y maker"] and p.sub_questions[1].focus == "news"
    assert plan_from_dict([], "fallback question").sub_questions[0].question == "fallback question"


def test_find_flagged_extracts_marked_sentences():
    text = f"Alpha costs 5 dollars [1]. Beta ships in 2027 {MARK}.\n- Gamma is blue {MARK}\n| Delta | 9 {MARK} |"
    flagged = find_flagged(text)
    assert any("Beta ships in 2027" in c for c in flagged) and any("Gamma is blue" in c for c in flagged)


async def test_reverify_confirms_or_removes(monkeypatch):
    import research_engine.research.reverify as rv

    async def fake_check(claim, deps):
        if "Beta" in claim:
            return True, rv.Source(n=0, url="https://new.example/b", title="B", quote="Beta ships in 2027")
        return False, None

    monkeypatch.setattr(rv, "_check_one", fake_check)
    ans = Answer(question="q", answer=f"Intro line.\n\n- Beta ships in 2027 {MARK}.\n- Gamma is blue {MARK}.\n",
                 sources=[], mode="deep", citation_report={"claims": 3, "supported": 1, "unsupported": 2})
    out = await reverify_claims(ans, deps=None)
    assert "Beta ships in 2027 [1]." in out.answer and "Gamma" not in out.answer and MARK not in out.answer
    assert out.sources[0].url == "https://new.example/b"
    assert out.citation_report["reverified"] == {"checked": 2, "confirmed": 1, "removed": 1}
