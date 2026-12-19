"""Number evidence into <source> blocks and write a cited answer / report."""

from __future__ import annotations

from ..llm.client import ChatMessage
from ..models import Chunk, Source
from ..safety import wrap_source
from ..textutil import estimate_tokens, truncate_tokens
from . import prompts


def number_sources(chunks: list[Chunk]) -> tuple[list[Source], dict[str, list[Chunk]]]:
    """One source per URL, numbered by best-ranked chunk order."""
    groups: dict[str, list[Chunk]] = {}
    for c in chunks:
        groups.setdefault(c.url, []).append(c)
    sources = []
    for i, (url, cs) in enumerate(groups.items(), 1):
        sources.append(Source(n=i, url=url, title=cs[0].title, quote=cs[0].text[:300], published=cs[0].published,
                              fetched_at=cs[0].fetched_at))
    return sources, groups


def sources_block(sources: list[Source], groups: dict[str, list[Chunk]], max_tokens: int) -> str:
    per_source = max(150, max_tokens // max(1, len(sources)))
    parts = []
    for s in sources:
        body = "\n…\n".join(sorted((c.text for c in groups[s.url]), key=lambda t: 0))
        parts.append(wrap_source(s.n, s.title, s.url, truncate_tokens(body, per_source), s.published))
    return "Sources:\n" + "\n\n".join(parts)


async def write_answer(question: str, chunks: list[Chunk], llm, *, notes: str = "", style: str = "answer",
                       outline: list[str] | None = None, max_evidence_tokens: int = 9000,
                       max_tokens: int = 1400) -> tuple[str, list[Source]]:
    sources, groups = number_sources(chunks)
    if not sources:
        return "I could not find any usable sources for this question.", []
    block = sources_block(sources, groups, max_evidence_tokens - estimate_tokens(notes))
    messages = [ChatMessage("system", prompts.writer_system()),
                ChatMessage("user", prompts.writer_user(question, block, notes, style, outline))]
    text = (await llm.complete(messages, max_tokens=max_tokens, temperature=0.2)).strip()
    if not text:  # reasoning models can spend the whole budget thinking and return nothing: retry with more room
        text = (await llm.complete(messages, max_tokens=min(8000, max_tokens * 3), temperature=0.2)).strip()
    if not text and notes.strip():  # never lose a finished research run to an empty write
        text = "(The writer returned no text; these are the research notes gathered.)\n\n" + notes.strip()
    return text, sources
