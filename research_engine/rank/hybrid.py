"""Evidence ranking: BM25 + embedding RRF -> cross-encoder rerank -> priors -> de-dup -> MMR diversity -> domain cap."""

from __future__ import annotations

import numpy as np

from ..models import Chunk
from ..textutil import domain_of, simhash, tokenize
from .bm25 import BM25
from .domains import domain_prior
from .models import Embedder, Reranker


def _rrf(rank_lists: list[list[int]], k: int = 60) -> dict[int, float]:
    out: dict[int, float] = {}
    for ranks in rank_lists:
        for pos, idx in enumerate(ranks):
            out[idx] = out.get(idx, 0.0) + 1.0 / (k + pos + 1)
    return out


def _fresh_boost(published: str | None) -> float:
    from .urls import _age_days

    age = _age_days(published)
    if age is None:
        return 0.0
    return 0.1 if age <= 60 else 0.06 if age <= 180 else 0.03 if age <= 365 else -0.04 if age <= 730 else -0.1


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + np.exp(-x))


def rank_chunks(query: str, chunks: list[Chunk], *, top_k: int = 12, max_per_domain: int = 5, mmr_lambda: float = 0.7,
                embedder: Embedder | None = None, reranker: Reranker | None = None, candidates: int = 90, max_per_url: int = 3,
                freshness: bool = False, prefilter: int = 120) -> list[Chunk]:
    if not chunks:
        return []
    q_tokens = tokenize(query)
    bm = BM25([tokenize(c.text) for c in chunks]).scores(q_tokens)
    if len(chunks) > prefilter:  # bound CPU cost of embeddings: BM25 top-N + each document's lead chunk
        keep = set(sorted(range(len(chunks)), key=lambda i: bm[i], reverse=True)[:prefilter])
        firsts: dict[str, int] = {}
        for i, c in enumerate(chunks):
            firsts.setdefault(c.url, i)
        keep |= set(firsts.values())
        idx = sorted(keep)
        chunks = [chunks[i] for i in idx]
        bm = [bm[i] for i in idx]
    lists = [sorted(range(len(chunks)), key=lambda i: bm[i], reverse=True)]
    vecs = embedder.embed([c.text for c in chunks]) if embedder else None
    qv = embedder.embed_query(query) if (embedder and vecs is not None) else None
    if vecs is not None and qv is not None:
        cos = vecs @ qv
        lists.append(list(np.argsort(-cos)))
    fused = _rrf(lists)
    cand = sorted(fused, key=lambda i: fused[i], reverse=True)[:candidates]
    rr = reranker.score(query, [chunks[i].text for i in cand]) if reranker else None
    base: dict[int, float] = {}
    top_fused = max(fused[i] for i in cand) or 1.0
    for j, i in enumerate(cand):
        rel = _sigmoid(rr[j]) if rr is not None else fused[i] / top_fused
        if rr is None and bm[i] == 0 and (vecs is None):
            rel *= 0.3
        s = rel + domain_prior(chunks[i].url) * 0.5
        if freshness:
            s += _fresh_boost(chunks[i].published)
        if "injection" in chunks[i].flags:
            s *= 0.2
        base[i] = s
    order = sorted(cand, key=lambda i: base[i], reverse=True)
    # near-duplicate collapse (syndicated / mirrored text); one simhash per chunk, compared by Hamming distance
    hashes = {i: simhash(chunks[i].text) for i in order}
    kept: list[int] = []
    for i in order:
        if any(bin(hashes[i] ^ hashes[k]).count("1") <= 3 for k in kept[:40]):
            continue
        kept.append(i)
    # MMR diversity + domain cap
    selected: list[int] = []
    per_domain: dict[str, int] = {}
    per_url: dict[str, int] = {}
    pool = list(kept)
    while pool and len(selected) < top_k:
        best, best_score = None, -1e9
        for i in pool:
            dom = domain_of(chunks[i].url)
            if per_domain.get(dom, 0) >= max_per_domain or per_url.get(chunks[i].url, 0) >= max_per_url:
                continue
            redundancy = 0.0
            if vecs is not None and selected:
                redundancy = float(max(vecs[i] @ vecs[s] for s in selected))
            score = mmr_lambda * base[i] - (1 - mmr_lambda) * redundancy
            if score > best_score:
                best, best_score = i, score
        if best is None:
            break
        pool.remove(best)
        selected.append(best)
        dom = domain_of(chunks[best].url)
        per_domain[dom] = per_domain.get(dom, 0) + 1
        per_url[chunks[best].url] = per_url.get(chunks[best].url, 0) + 1
    return [chunks[i].model_copy(update={"score": round(float(base[i]), 4)}) for i in selected]
