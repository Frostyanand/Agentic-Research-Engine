"""LLM client protocol + JSON-mode helper with repair and one retry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .jsonfix import extract_json


@dataclass
class ChatMessage:
    role: str
    content: str


class LLMBadOutput(Exception):
    pass


class LLMClient(Protocol):
    name: str

    async def complete(self, messages: list[ChatMessage], *, max_tokens: int = 1024, temperature: float = 0.2,
                       json_mode: bool = False) -> str: ...

    async def healthy(self) -> bool: ...

    async def close(self) -> None: ...


async def complete_json(client: LLMClient, messages: list[ChatMessage], schema_hint: str, *,
                        max_tokens: int = 1200, temperature: float = 0.1):
    text = await client.complete(messages, max_tokens=max_tokens, temperature=temperature, json_mode=True)
    try:
        return extract_json(text)
    except ValueError:
        retry = list(messages) + [ChatMessage("assistant", text[:2000]),
                                  ChatMessage("user", f"That was not valid JSON. Return ONLY valid JSON matching: {schema_hint}")]
        text = await client.complete(retry, max_tokens=max_tokens, temperature=0.0, json_mode=True)
        try:
            return extract_json(text)
        except ValueError as exc:
            raise LLMBadOutput(text[:300]) from exc
