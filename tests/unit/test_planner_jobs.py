import asyncio

import pytest

from research_engine.jobs import JobManager
from research_engine.models import Answer
from research_engine.research.dedupe import dedupe_queries
from research_engine.research.planner import classify_effort, plan
from tests.fakes import FakeLLM

pytestmark = pytest.mark.unit


def test_classify_effort():
    assert classify_effort("Who created Python?") == "quick"
    assert classify_effort("Compare Rust vs Go for backend services") == "standard"
    assert classify_effort("Write a comprehensive report comparing Tavily, Exa, Brave and SearXNG for AI agents, "
                           "covering pricing, quality, latency and self-hosting trade-offs") == "deep"


def test_dedupe_queries():
    out = dedupe_queries(["python latest version", "Python Latest Version", "rust async runtime"],
                         ["latest python version"])
    assert out == ["rust async runtime"]


async def test_plan_parses_and_caps():
    llm = FakeLLM([("plan web research", '{"sub_questions": [{"question": "A?", "queries": ["a1", "a2"], "focus": "news"},'
                                         '{"question": "B?", "queries": [], "focus": "weird"},'
                                         '{"question": "C?", "queries": ["c"]}, {"question": "D?"}],'
                                         '"outline": ["Intro"], "time_sensitive": false}')])
    p = await plan("Compare X vs Y", "standard", llm)
    assert [s.question for s in p.sub_questions] == ["A?", "B?", "C?"]
    assert p.sub_questions[0].focus == "news" and p.sub_questions[1].focus == "web"
    assert p.sub_questions[1].queries == ["B?"] and p.outline == ["Intro"]


async def test_plan_falls_back_on_garbage():
    p = await plan("Compare X vs Y", "standard", FakeLLM([(".*", "not json")]))
    assert len(p.sub_questions) == 1 and p.sub_questions[0].question == "Compare X vs Y"


async def test_job_lifecycle_and_events():
    jm = JobManager()

    async def work(emit, cancel):
        emit("plan", "p")
        await asyncio.sleep(0.05)
        emit("write", "w")
        return Answer(question="q", answer="a")

    jid = jm.start("research", {"q": 1}, work)
    seen = [e.type async for e in jm.events(jid)]
    job = jm.get(jid)
    assert job.state == "done" and job.result.answer == "a" and job.progress == 1.0
    assert seen[:3] == ["start", "plan", "write"]


async def test_job_cancel():
    jm = JobManager()

    async def slow(emit, cancel):
        await asyncio.sleep(10)

    jid = jm.start("research", {}, slow)
    await asyncio.sleep(0.05)
    assert jm.cancel(jid)
    job = await jm.wait(jid, 2)
    assert job.state == "cancelled"


async def test_job_error():
    jm = JobManager()

    async def boom(emit, cancel):
        raise ValueError("bad")

    jid = jm.start("research", {}, boom)
    job = await jm.wait(jid, 2)
    assert job.state == "error" and "bad" in job.error
