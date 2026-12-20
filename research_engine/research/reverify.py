"""Second pass over claims that failed citation checks: search for each one afresh, then confirm it with a new source
or drop it. A claim nobody can corroborate should not ship in a report (inside a table it stays flagged instead)."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone

from ..llm.client import ChatMessage, complete_json
from ..models import Answer, Source
from . import prompts
from .citations import CITE, _support, split_claims
from .export import stamp_answer
from .quick import gather_evidence, rank, search_many

MARK = "*(unverified)*"
MAX_CLAIMS = 8


def find_flagged(text: str) -> list[str]:
    """Sentences carrying the unverified marker, without the marker."""
    return [c.replace(MARK, "").strip() for c in split_claims(text) if MARK in c]


async def _check_one(claim: str, deps) -> tuple[bool, Source | None]:
    body = CITE.sub("", claim).strip()
    query = re.sub(r"\s+", " ", body)[:220]
    hits, _errors, _ = await search_many(deps, [query], focus="web", time_range=None, max_results=8)
    if not hits:
        return False, None
    chunks, _ = await gather_evidence(deps, query, hits, max_sources=3, rank_query=query, deadline_s=14)
    if not chunks:
        return False, None
    top = rank(deps, query, chunks, 4)
    best = max(top, key=lambda c: _support(claim, c.text), default=None)
    if best is not None and _support(claim, best.text) >= 0.5:
        return True, _source_for(best)
    # not lexically confirmed: let the verifier model look at the best two passages
    try:
        verifier = await deps.llm.get("verifier")
        ev = " … ".join(c.text[:900] for c in top[:2])
        data = await complete_json(verifier, [ChatMessage("user", prompts.judge_prompt(
            f"Claim 0: {body}\nEvidence: {ev}"))], prompts.JUDGE_SCHEMA, max_tokens=200)
        ok = any(bool(v.get("supported")) for v in data.get("verdicts", []) if isinstance(v, dict))
    except Exception:
        ok = False
    return (ok, _source_for(top[0])) if ok and top else (False, None)


def _source_for(chunk) -> Source:
    return Source(n=0, url=chunk.url, title=chunk.title, quote=chunk.text[:300], published=chunk.published,
                  fetched_at=chunk.fetched_at or datetime.now(timezone.utc).isoformat(timespec="seconds"))


async def reverify_claims(answer: Answer, *, deps, budget=None, cancel=None,
                          focus: str = "web", time_sensitive: bool = False) -> Answer:
    flagged = find_flagged(answer.answer)[:MAX_CLAIMS]
    if not flagged:
        return answer
    sem = asyncio.Semaphore(3)

    async def one(c: str):
        async with sem:
            if cancel is not None and cancel.is_set():
                return False, None
            try:
                return await asyncio.wait_for(_check_one(c, deps), 60)
            except Exception:
                return False, None

    results = await asyncio.gather(*(one(c) for c in flagged))
    text, sources = answer.answer, list(answer.sources)
    confirmed = removed = 0
    for claim, (ok, src) in zip(flagged, results):
        marked = next((c for c in split_claims(text) if MARK in c and c.replace(MARK, "").strip() == claim), None)
        if marked is None:
            continue
        if ok and src is not None:
            n = next((s.n for s in sources if s.url == src.url), None)
            if n is None:
                n = max((s.n for s in sources), default=0) + 1
                sources.append(src.model_copy(update={"n": n}))
            text = text.replace(marked, marked.replace(" " + MARK, f" [{n}]").replace(MARK, f"[{n}]"), 1)
            confirmed += 1
        else:
            line = next((ln for ln in text.splitlines() if marked in ln), "")
            if line.lstrip().startswith("|"):
                continue  # keep table rows, still flagged
            text = text.replace(marked, "", 1)
            text = re.sub(r"^[ \t]*(?:[-*]|\d+\.)[ \t]*$\n?", "", text, flags=re.M)  # drop emptied bullets
            text = re.sub(r"[ \t]+\n", "\n", text)
            removed += 1
    rep = dict(answer.citation_report)
    rep["reverified"] = {"checked": len(flagged), "confirmed": confirmed, "removed": removed}
    rep["claims"] = max(0, rep.get("claims", 0) - removed)
    rep["supported"] = rep.get("supported", 0) + confirmed
    rep["unsupported"] = max(0, rep.get("unsupported", 0) - confirmed - removed)
    rep["support_rate"] = round(rep["supported"] / max(1, rep["claims"]), 3)
    warnings = list(answer.warnings)
    if rep["supported"] > 0 and "no_citations" in warnings:
        warnings.remove("no_citations")
    elif rep["supported"] == 0 and rep["claims"] == 0 and "no_citations" not in warnings:
        warnings.append("no_citations")
    updated = answer.model_copy(update={"answer": text, "sources": sources, "citation_report": rep, "warnings": warnings})
    return stamp_answer(updated, focus=focus, time_sensitive=time_sensitive)
