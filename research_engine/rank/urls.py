"""Rank search hits before fetching: fused provider rank + lexical relevance + domain prior + freshness."""

from __future__ import annotations

import datetime as dt
import re

from ..models import SearchHit
from ..textutil import tokenize
from .bm25 import BM25
from .domains import domain_prior, is_blocked

_YEAR = re.compile(r"(20\d\d)")


def _age_days(published: str | None) -> float | None:
    if not published:
        return None
    try:
        d = dt.datetime.fromisoformat(published.replace("Z", "+00:00")[:25])
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return (dt.datetime.now(dt.timezone.utc) - d).days
    except ValueError:
        m = _YEAR.search(published)
        if m:
            return (dt.datetime.now(dt.timezone.utc).year - int(m.group(1))) * 365
    return None


def rank_hits(query: str, hits: list[SearchHit], top_n: int = 10, *, freshness: bool = False) -> list[SearchHit]:
    hits = [h for h in hits if not is_blocked(h.url)]
    if not hits:
        return []
    bm = BM25([tokenize(h.title + " " + h.snippet) for h in hits]).scores(tokenize(query))
    top = max(bm) or 1.0
    fused_top = max(h.score for h in hits) or 1.0
    scored = []
    for h, b in zip(hits, bm):
        s = 0.5 * (h.score / fused_top) + 0.35 * (b / top) + domain_prior(h.url) + 0.05 * (len(h.providers) - 1)
        if freshness:
            age = _age_days(h.published)
            if age is not None:
                s += 0.25 if age <= 30 else 0.15 if age <= 180 else 0.05 if age <= 365 else -0.1
        scored.append((s, h))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [h.model_copy(update={"score": round(s, 4)}) for s, h in scored[:top_n]]
