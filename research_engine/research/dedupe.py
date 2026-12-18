"""Drop search queries that are near-duplicates of ones already run (Jina DeepResearch style)."""

from __future__ import annotations

import numpy as np

from ..textutil import jaccard


def dedupe_queries(new: list[str], seen: list[str], threshold: float = 0.8, embedder=None) -> list[str]:
    out: list[str] = []
    pool = list(seen)
    vecs = None
    if embedder is not None and new:
        allv = embedder.embed(pool + new) if pool or new else None
        vecs = allv
    for i, q in enumerate(new):
        q = q.strip()
        if not q:
            continue
        dup = False
        for j, s in enumerate(pool):
            if q.lower() == s.lower() or jaccard(q, s) >= threshold:
                dup = True
                break
        if not dup and vecs is not None:
            qi = len(seen) + i
            others = list(range(len(seen))) + [len(seen) + new.index(o) for o in out]
            if others and float(np.max(vecs[others] @ vecs[qi])) >= 0.93:
                dup = True
        if not dup:
            out.append(q)
            pool.append(q)
    return out
