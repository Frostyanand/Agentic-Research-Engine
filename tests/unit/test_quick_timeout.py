import asyncio

import pytest

from research_engine.llm.router import LLMUnavailable
from research_engine.research import quick


def test_quick_write_timeout_is_bounded():
    assert 30 <= quick.QUICK_WRITE_TIMEOUT_S <= 150


def test_hung_writer_fails_fast(monkeypatch):
    async def hang(*a, **k):
        await asyncio.sleep(60)

    monkeypatch.setattr(quick, "QUICK_WRITE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(quick, "write_answer", hang)

    class W:
        name = "w"

    class Deps:
        class llm:
            @staticmethod
            async def get(_):
                return W()

    async def fake_standalone(q, m, w):
        return q

    async def fake_ctx(*a, **k):
        class P:
            chunks = []
            stats = {"elapsed_s": 0}
        return P()

    monkeypatch.setattr(quick, "standalone_question", fake_standalone)
    monkeypatch.setattr(quick, "_evidence_budget", lambda d: 1000)
    monkeypatch.setattr(quick, "build_context", fake_ctx)
    with pytest.raises(LLMUnavailable):
        asyncio.run(quick.quick_answer("who won", deps=Deps()))
