"""Test doubles: scripted LLM and in-memory search provider."""

from __future__ import annotations

import json
import re
from typing import Callable

from research_engine.llm.client import ChatMessage
from research_engine.models import SearchHit


class FakeSearchProvider:
    def __init__(self, name: str, results: dict[str, list[tuple[str, str, str]]] | Callable | None = None,
                 fail: Exception | None = None):
        self.name = name
        self.results = results or {}
        self.fail = fail
        self.calls: list[str] = []

    def available(self) -> bool:
        return True

    async def search(self, query, *, max_results, time_range, focus):
        self.calls.append(query)
        if self.fail:
            raise self.fail
        rows = self.results(query) if callable(self.results) else self.results.get(query, self.results.get("*", []))
        return [SearchHit(url=u, title=t, snippet=s, provider=self.name, rank=i + 1, providers=[self.name])
                for i, (u, t, s) in enumerate(rows[:max_results])]


class FakeLLM:
    """Responds by matching regex keys against the last user message; records every prompt."""

    def __init__(self, rules: list[tuple[str, str | Callable[[str], str]]] | None = None, name: str = "fake"):
        self.rules = rules or []
        self.name = name
        self.prompts: list[list[ChatMessage]] = []

    async def complete(self, messages, *, max_tokens=1024, temperature=0.2, json_mode=False) -> str:
        self.prompts.append(list(messages))
        text = "\n".join(m.content for m in messages)
        for pattern, reply in self.rules:
            if re.search(pattern, text, re.S | re.I):
                return reply(text) if callable(reply) else reply
        return json.dumps({}) if json_mode else "I could not find enough information."

    async def healthy(self) -> bool:
        return True

    async def close(self) -> None:
        return None


class FakeRouter:
    def __init__(self, llm: FakeLLM | None):
        self.llm = llm

    async def get(self, role: str):
        from research_engine.llm.router import LLMUnavailable

        if self.llm is None:
            raise LLMUnavailable("no llm in test")
        return self.llm

    async def status(self) -> dict:
        return {"local": self.llm is not None, "cloud": False}

    async def close(self) -> None:
        return None
