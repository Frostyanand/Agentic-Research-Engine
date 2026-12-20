"""Regression test for DEF-P1-15: reverify_claims must re-stamp confidence, memory_event, warnings,
and decrement rep['claims'] when unverified claims are removed."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from research_engine.models import Answer, Source
from research_engine.research.export import stamp_answer
from research_engine.research.reverify import MARK, reverify_claims


def test_reverify_restamps_confidence_memory_event_and_claims(monkeypatch):
    src1 = Source(n=1, url="https://example.com/a", title="Source A", domain="example.com", quote="Fact A is verified.")
    ans = Answer(
        question="What happened with Project Cobalt?",
        answer=f"Fact A is verified [1]. Unverified bogus claim {MARK}.",
        sources=[src1],
        mode="deep",
        citation_report={"claims": 2, "supported": 1, "unsupported": 1, "support_rate": 0.5, "unsupported_claims": ["Unverified bogus claim"]},
    )
    ans = stamp_answer(ans, focus="web", time_sensitive=False)
    old_conf = ans.confidence
    old_mem_content = ans.memory_event["content"]

    async def fake_check_one(claim, deps):
        return False, None  # claim could NOT be verified -> should be removed

    monkeypatch.setattr("research_engine.research.reverify._check_one", fake_check_one)

    updated = asyncio.run(reverify_claims(ans, deps=object(), budget=None, cancel=None))
    rep = updated.citation_report

    assert rep["reverified"]["removed"] == 1
    assert rep["claims"] == 1, f"Expected claims decremented to 1 after removing 1 claim, got {rep['claims']}"
    assert rep["support_rate"] == 1.0, f"Expected support_rate=1.0, got {rep['support_rate']}"
    assert updated.confidence > old_conf, f"Expected confidence re-stamped above {old_conf}, got {updated.confidence}"
    assert "Unverified bogus claim" not in updated.memory_event["content"], "memory_event content was not re-stamped"
    assert updated.memory_event["content"] != old_mem_content
