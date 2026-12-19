import asyncio

from research_engine.models import Chunk
from research_engine.research.writer import write_answer


class _Llm:
    def __init__(self, outs):
        self.outs, self.calls = list(outs), []

    async def complete(self, messages, max_tokens=0, temperature=0.0):
        self.calls.append(max_tokens)
        return self.outs.pop(0)


def _chunks():
    return [Chunk(id="c1", url="https://a.com/x", title="A", text="Alpha costs 5 dollars.", domain="a.com")]


def test_empty_write_retries_with_more_tokens():
    llm = _Llm(["", "Alpha costs $5 [1]."])
    text, _ = asyncio.run(write_answer("price?", _chunks(), llm, max_tokens=1000))
    assert text == "Alpha costs $5 [1]." and llm.calls == [1000, 3000]


def test_empty_twice_falls_back_to_notes():
    llm = _Llm(["", ""])
    text, _ = asyncio.run(write_answer("price?", _chunks(), llm, notes="## note\nAlpha is 5", max_tokens=1000))
    assert "Alpha is 5" in text
