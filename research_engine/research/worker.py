"""Research one sub-question: search -> fetch new URLs -> rank -> extract cited notes -> follow up if unanswered."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from ..llm.client import ChatMessage, complete_json
from ..models import Chunk
from . import prompts
from .dedupe import dedupe_queries
from .planner import SubQ
from .quick import gather_evidence, rank, search_many
from .writer import number_sources, sources_block


@dataclass
class Note:
    claim: str
    urls: list[str]


@dataclass
class Findings:
    subq: SubQ
    notes: list[Note] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)
    answered: bool = False
    missing: list[str] = field(default_factory=list)
    queries_run: list[str] = field(default_factory=list)


@dataclass
class RunContext:
    question: str
    deps: object
    budget: object
    emit: object
    pages: dict = field(default_factory=dict)  # url -> fetch task, shared by all workers
    seen_queries: list = field(default_factory=list)
    time_sensitive: bool = False
    pages_per_subq: int = 6
    rounds: int = 2
    time_range: str | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


async def _extract_notes(subq: SubQ, run: RunContext, chunks: list[Chunk]) -> tuple[list[Note], bool, list[str], list[str]]:
    from ..llm.router import LLMUnavailable

    try:
        llm = await run.deps.llm.get("worker")
    except LLMUnavailable:
        return [Note(c.text[:300], [c.url]) for c in chunks[:5]], False, [], []
    sources, groups = number_sources(chunks)
    block = sources_block(sources, groups, int(min(5000, run.deps.settings.llm.local_num_ctx * 0.45)))
    run.budget.spend_llm()
    try:
        data = await complete_json(llm, [ChatMessage("user", prompts.notes_prompt(subq.question, run.question, block))],
                                   prompts.NOTES_SCHEMA, max_tokens=1100)
    except Exception:
        return [Note(c.text[:300], [c.url]) for c in chunks[:5]], False, [], []
    by_n = {s.n: s.url for s in sources}
    notes = []
    for item in (data.get("notes") or []) if isinstance(data, dict) else []:
        if not isinstance(item, dict) or not str(item.get("claim", "")).strip():
            continue
        nums = [int(n) for n in (item.get("sources") or []) if str(n).isdigit() and int(n) in by_n]
        if nums:
            notes.append(Note(str(item["claim"]).strip(), [by_n[n] for n in nums]))
    answered = bool(data.get("answered")) if isinstance(data, dict) else False
    missing = [str(m) for m in (data.get("missing") or [])][:3] if isinstance(data, dict) else []
    follow = [str(q) for q in (data.get("followup_queries") or [])][:3] if isinstance(data, dict) else []
    return notes[:12], answered, missing, follow


async def research_subquestion(subq: SubQ, run: RunContext) -> Findings:
    f = Findings(subq=subq)
    queries = list(subq.queries)
    for rnd in range(run.rounds):
        if run.budget.exhausted:
            run.emit("budget", f"budget exhausted before round {rnd + 1} of: {subq.question}")
            break
        async with run.lock:
            queries = dedupe_queries(queries, run.seen_queries, embedder=None)
            run.seen_queries.extend(queries)
        if not queries:
            break
        f.queries_run.extend(queries)
        run.emit("search", f"searching: {', '.join(queries)}", {"subq": subq.question, "queries": queries})
        hits, errors, _ = await search_many(run.deps, queries, focus=subq.focus, time_range=run.time_range)
        if errors and not hits:
            run.emit("search_error", f"all providers failed for {queries}", {"errors": errors})
        chunks, results = await gather_evidence(run.deps, subq.question, hits, max_sources=run.pages_per_subq,
                                                shared=run.pages, budget=run.budget, freshness=run.time_sensitive,
                                                rank_query=subq.question + " " + run.question,
                                                deadline_s=float(run.deps.settings.fetch.get("evidence_deadline_deep_s", 25)))
        ok = sum(r.ok for r in results)
        run.emit("fetch", f"read {ok}/{len(results)} pages for: {subq.question}",
                 {"subq": subq.question, "ok": ok, "total": len(results)})
        top = await asyncio.to_thread(rank, run.deps, subq.question, f.chunks + chunks, 10)
        f.chunks = top
        if not top:
            queries = [f"{subq.question}"] if rnd == 0 else []
            continue
        notes, answered, missing, follow = await _extract_notes(subq, run, top)
        known = {n.claim for n in f.notes}
        f.notes.extend(n for n in notes if n.claim not in known)
        f.answered, f.missing = answered, missing
        run.emit("notes", f"{len(notes)} notes for: {subq.question} (answered={answered})",
                 {"subq": subq.question, "notes": len(notes), "answered": answered})
        if answered or not follow:
            break
        queries = follow
    return f
