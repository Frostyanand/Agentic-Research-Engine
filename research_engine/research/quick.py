"""Fast paths: build_context (no LLM, evidence pack) and quick_answer (one search round + cited answer)."""

from __future__ import annotations

import asyncio
import math
import re
import time

from ..llm.client import ChatMessage
from ..llm.router import LLMUnavailable
from ..models import Answer, Chunk, ContextPack, FetchResult, SearchHit
from ..rank.chunker import chunk_document
from ..rank.hybrid import rank_chunks
from ..rank.urls import rank_hits
from ..search.router import rrf_merge
from ..textutil import tokenize
from . import prompts
from .citations import renumber, verify_citations
from .export import stamp_answer, stamp_context
from .writer import number_sources, write_answer

TIME_CUE = re.compile(r"\b(latest|newest|current(ly)?|today|now|recent(ly)?|this (week|month|year)|upcoming|"
                      r"20[2-3]\d|price|prices|news|release[sd]?|version|score|standings|ceo|president|weather|"
                      r"status|update[sd]?|bill|act|amendment|law|budget|election)\b", re.I)


# Quick lookups rank fewer chunks than deep research (BM25 top-N get embedded, the best candidates get reranked): the
# embed + rerank passes were the single slowest stage (5-10 s on a busy CPU) for little gain on a one-fact question.
QUICK_PREFILTER = 56
QUICK_WRITE_TIMEOUT_S = 90.0  # a quick answer that has not been written after this long is a hung provider
QUICK_CANDIDATES = 24

_ANAPHORA = re.compile(r"\b(it|its|they|them|their|he|him|his|she|her|that|this|those|these|there|then|also|too|same|former|latter|"
                       r"above|previous|earlier|more|another|other one)\b", re.I)


def needs_rewrite(question: str, messages: list[dict] | None) -> bool:
    """Only a follow-up that leans on earlier turns needs rewriting into a standalone query (one LLM call, ~5 s)."""
    q = question.strip()
    prior = [m for m in (messages or []) if str(m.get("content", "")).strip() != q]
    if not prior:
        return False  # nothing earlier to lean on
    return len(q.split()) < 4 or bool(_ANAPHORA.search(q))


def is_time_sensitive(question: str) -> bool:
    return bool(TIME_CUE.search(question))


def query_variants(question: str) -> list[str]:
    q = question.strip().rstrip("?")
    out = [q]
    keywords = " ".join(tokenize(q))
    if keywords and keywords.lower() != q.lower() and len(keywords.split()) >= 2:
        out.append(keywords)
    if is_time_sensitive(q) and not re.search(r"20[2-3]\d", q):
        out.append(f"{keywords or q} {prompts.today()[:4]}")
    return out[:3]


async def search_many(deps, queries: list[str], *, focus: str, time_range: str | None, max_results: int = 10):
    resps = await asyncio.gather(*(deps.search.search(q, max_results=max_results, focus=focus, time_range=time_range)
                                   for q in queries))
    errors = {}
    for r in resps:
        errors.update(r.errors)
    return rrf_merge([r.hits for r in resps]), errors, resps


def snippet_chunks(hits: list[SearchHit]) -> list[Chunk]:
    return [Chunk(id=f"snip-{i}", url=h.url, title=h.title, text=f"{h.title}. {h.snippet}", published=h.published,
                  flags=["snippet"]) for i, h in enumerate(hits) if h.snippet]


_BACKGROUND: set = set()  # straggler fetches still running after the evidence deadline (kept referenced)


async def _wait_enough(tasks: list, want_ok: int, deadline_s: float) -> list[FetchResult]:
    """Wait until `want_ok` successful pages are in or the deadline passes; return the results finished so far."""
    pending = set(tasks)
    finished: list[FetchResult] = []
    end = asyncio.get_running_loop().time() + deadline_s
    while pending:
        left = end - asyncio.get_running_loop().time()
        if left <= 0:
            break
        done, pending = await asyncio.wait(pending, timeout=left, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if not t.cancelled() and t.exception() is None:
                finished.append(t.result())
        if sum(r.ok for r in finished) >= want_ok:
            break
    for t in pending:
        _BACKGROUND.add(t)
        t.add_done_callback(_BACKGROUND.discard)
    order = {id(t): i for i, t in enumerate(tasks)}
    by_task = {id(t): t.result() for t in tasks if t.done() and not t.cancelled() and t.exception() is None}
    return [by_task[i] for i in sorted(by_task, key=lambda k: order[k])] if by_task else finished


async def gather_evidence(deps, question: str, hits: list[SearchHit], *, max_sources: int,
                          shared: dict | None = None, budget=None, render: str | None = None, freshness: bool = False,
                          rank_query: str | None = None, deadline_s: float | None = None) -> tuple[list[Chunk], list[FetchResult]]:
    """Fetch the best hits, chunk, and return chunks + fetch results.

    `shared` (url -> asyncio.Task[FetchResult]) lets parallel workers reuse pages another worker already fetched or is
    fetching; only genuinely new fetches spend the page budget."""
    ranked = rank_hits(rank_query or question, hits, top_n=max(max_sources * 3, 10), freshness=freshness)
    want = ranked[: math.ceil(max_sources * 1.5)]
    tasks: list[asyncio.Task] = []
    new = 0
    for h in want:
        if shared is not None and h.url in shared:
            tasks.append(shared[h.url])
            continue
        if budget is not None and budget.pages_left - new <= 0:
            continue
        task = asyncio.ensure_future(deps.fetcher.fetch(h.url, render=render))
        new += 1
        tasks.append(task)
        if shared is not None:
            shared[h.url] = task
    if budget is not None:
        budget.spend_page(new)
    deadline = deadline_s if deadline_s is not None else float(deps.settings.fetch.get("evidence_deadline_s", 12))
    results = await _wait_enough(tasks, max_sources, deadline) if tasks else []
    s = deps.settings.rank
    ok_docs = [r for r in results if r.ok][:max_sources + 2]

    def _chunk_all() -> list[Chunk]:  # CPU work off the event loop (keeps /health and other requests responsive)
        out: list[Chunk] = []
        for r in ok_docs:
            out.extend(chunk_document(r, s.chunk_tokens, s.chunk_overlap))
        return out

    chunks: list[Chunk] = await asyncio.to_thread(_chunk_all)
    hit_by_url = {h.url: h for h in want}
    for c in chunks:  # carry search-result dates when the page had none
        if not c.published and c.url in hit_by_url:
            c.published = hit_by_url[c.url].published
    fetched_urls = {r.url for r in ok_docs} | {r.final_url for r in ok_docs}
    chunks.extend(c for c in snippet_chunks(want) if c.url not in fetched_urls)
    return chunks, results


def rank(deps, query: str, chunks: list[Chunk], top_k: int, freshness: bool | None = None, *, quick: bool = False) -> list[Chunk]:
    s = deps.settings.rank
    fresh = is_time_sensitive(query) if freshness is None else freshness
    extra = {"prefilter": QUICK_PREFILTER, "candidates": QUICK_CANDIDATES} if quick else {}  # CPU embedding/rerank dominated quick lookups
    return rank_chunks(query, chunks, top_k=top_k, max_per_domain=s.max_per_domain, mmr_lambda=s.mmr_lambda,
                       embedder=deps.embedder, reranker=deps.reranker, freshness=fresh, **extra)


async def build_context(question: str, *, deps, focus: str = "web", time_range: str | None = None,
                        max_sources: int = 8, max_chunks: int = 12, render: str | None = None,
                        emit=None) -> ContextPack:
    started = time.monotonic()
    queries = query_variants(question)
    _say(emit, "search", "Searching the web")
    t = time.monotonic()
    hits, errors, _ = await search_many(deps, queries, focus=focus, time_range=time_range)
    search_s = time.monotonic() - t
    _say(emit, "fetch", f"Reading the best of {len(hits)} results")
    t = time.monotonic()
    chunks, results = await gather_evidence(deps, question, hits, max_sources=max_sources, render=render,
                                            freshness=is_time_sensitive(question))
    fetch_s = time.monotonic() - t
    _say(emit, "rank", "Picking the evidence")
    t = time.monotonic()
    top = await asyncio.to_thread(lambda: rank(deps, question, chunks, max_chunks, quick=True))
    rank_s = time.monotonic() - t
    sources, _ = number_sources(top)
    stats = {"queries": len(queries), "hits": len(hits), "pages_fetched": len(results),
             "pages_ok": sum(r.ok for r in results), "chunks_considered": len(chunks), "chunks": len(top),
             "elapsed_s": round(time.monotonic() - started, 2),
             "timing_s": {"search": round(search_s, 2), "fetch": round(fetch_s, 2), "rank": round(rank_s, 2)},
             "fetch_errors": {r.url: r.error for r in results if not r.ok}}
    pack = ContextPack(question=question, queries=queries, chunks=top, sources=sources, stats=stats, errors=errors)
    return stamp_context(pack, focus=focus, time_sensitive=is_time_sensitive(question))


def _say(emit, kind: str, message: str) -> None:
    """Progress event for the caller's status line (job events); never raises."""
    if emit is not None:
        try:
            emit(kind, message)
        except Exception:
            pass


async def standalone_question(question: str, messages: list[dict] | None, llm) -> str:
    if not needs_rewrite(question, messages):
        return question
    history = "\n".join(f"{m.get('role', 'user')}: {str(m.get('content', ''))[:600]}" for m in messages[-8:])
    try:
        text = await llm.complete([ChatMessage("user", prompts.rewrite_messages(history, question))], max_tokens=120,
                                  temperature=0.0)
        text = text.strip().strip('"').splitlines()[0] if text.strip() else ""
        return text if 5 < len(text) < 400 else question
    except Exception:
        return question


async def finalize(question: str, text: str, sources, chunks, deps, *, mode: str, stats: dict,
                   warnings: list[str] | None = None, focus: str = "web", time_sensitive: bool | None = None,
                   emit=None) -> Answer:
    _say(emit, "verify", "Checking the citations")
    text, sources = renumber(text, sources)
    try:
        verifier = await deps.llm.get("verifier")
    except LLMUnavailable:
        verifier = None
    t0 = time.monotonic()
    text, report = await verify_citations(text, sources, chunks, verifier, deps.embedder)  # embeds via onnx (GIL-free)
    text, sources = renumber(text, sources)  # drop sources whose only citations failed verification
    stats = dict(stats, verify_s=round(time.monotonic() - t0, 2))
    warnings = list(warnings or [])
    if not sources:
        warnings.append("no_citations")
    if report.get("unsupported"):
        warnings.append(f"{report['unsupported']} claim(s) failed citation verification and were marked unverified")
    ans = Answer(question=question, answer=text, sources=sources, mode=mode, stats=stats, citation_report=report,
                 warnings=warnings)
    ts = is_time_sensitive(question) if time_sensitive is None else time_sensitive
    return stamp_answer(ans, focus=focus, time_sensitive=ts)


async def quick_answer(question: str, *, deps, messages: list[dict] | None = None, focus: str = "web",
                       time_range: str | None = None, max_sources: int = 8, emit=None) -> Answer:
    started = time.monotonic()
    writer = await deps.llm.get("writer")  # raises LLMUnavailable early, before spending on search
    q = await standalone_question(question, messages, writer)
    pack = await build_context(q, deps=deps, focus=focus, time_range=time_range, max_sources=max_sources, max_chunks=12,
                              emit=emit)
    _say(emit, "write", "Writing the answer")
    t0 = time.monotonic()
    try:
        text, sources = await asyncio.wait_for(
            write_answer(q, pack.chunks, writer, max_evidence_tokens=_evidence_budget(deps)), QUICK_WRITE_TIMEOUT_S)
    except asyncio.TimeoutError:
        # A hung provider must not hold a quick lookup for minutes: fail fast with a readable reason.
        raise LLMUnavailable(f"the writer model did not answer within {QUICK_WRITE_TIMEOUT_S:.0f} s") from None
    chunks = pack.chunks
    followup = None
    if NOT_FOUND.search(text):  # one targeted follow-up round for multi-hop / missing pieces
        followup = await _follow_up(q, text, chunks, deps, writer, focus=focus, time_range=time_range,
                                    max_sources=max_sources)
        if followup:
            chunks, text, sources = followup
    write_s = round(time.monotonic() - t0, 2)
    stats = dict(pack.stats, mode="quick", retrieval_s=pack.stats["elapsed_s"], write_s=write_s,
                 followup_round=bool(followup),
                 elapsed_s=round(time.monotonic() - started, 2), llm=writer.name,
                 rewritten_question=q if q != question else None)
    return await finalize(question, text, sources, chunks, deps, mode="quick", stats=stats, focus=focus, emit=emit)


NOT_FOUND = re.compile(r"(could not|couldn't|cannot|can't|unable to) (find|determine|confirm|identify)|"
                       r"(do|does) not (contain|mention|specify|state|include|provide)|not (mentioned|specified|provided|"
                       r"stated|available) in the (provided )?sources|no information (about|on)", re.I)


async def _follow_up(question, draft, chunks, deps, writer, *, focus, time_range, max_sources):
    from ..llm.client import complete_json

    try:
        data = await complete_json(writer, [ChatMessage("user", prompts.gap_prompt(question, draft))],
                                   prompts.GAP_SCHEMA, max_tokens=200)
    except Exception:
        return None
    queries = [str(x).strip() for x in (data.get("queries") or []) if str(x).strip()][:2] if isinstance(data, dict) else []
    if not queries:
        return None
    hits, _, _ = await search_many(deps, queries, focus=focus, time_range=time_range)
    seen = {c.url for c in chunks}
    new_hits = [h for h in hits if h.url not in seen]
    more, _ = await gather_evidence(deps, " ".join(queries), new_hits, max_sources=max(3, max_sources // 2),
                                    rank_query=question + " " + " ".join(queries))
    if not more:
        return None
    merged = await asyncio.to_thread(rank, deps, question + " " + " ".join(queries), chunks + more, 14)
    text, sources = await write_answer(question, merged, writer, max_evidence_tokens=_evidence_budget(deps))
    return merged, text, sources


def _evidence_budget(deps) -> int:
    """Evidence tokens that fit the smallest context we may run on (local model) next to prompt + output."""
    return int(min(12000, max(2500, deps.settings.llm.local_num_ctx * 0.5)))
