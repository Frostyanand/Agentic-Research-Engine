"""Ranking with the real CPU ONNX embedding + reranker models (downloaded on first run, ~200 MB)."""

import pytest

from research_engine.models import Chunk
from research_engine.rank.hybrid import rank_chunks
from research_engine.rank.models import Embedder, Reranker

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def models():
    e, r = Embedder(), Reranker()
    if not (e.available and r.available):
        pytest.skip("ranking models unavailable")
    return e, r


def test_semantic_match_without_keyword_overlap(models):
    e, r = models
    chunks = [
        Chunk(id="a", url="https://a.com", text="The feline rested on the rug all afternoon."),
        Chunk(id="b", url="https://b.com", text="Quarterly revenue for the bank rose by four percent."),
        Chunk(id="c", url="https://c.com", text="Stock markets fell sharply after the interest rate decision."),
    ]
    out = rank_chunks("where did the cat sleep", chunks, top_k=3, embedder=e, reranker=r)
    assert out[0].id == "a"


def test_reranker_prefers_answering_passage(models):
    e, r = models
    chunks = [
        Chunk(id="q", url="https://a.com", text="Who designed Python? Many people ask who designed Python and why."),
        Chunk(id="ans", url="https://b.com", text="Python was created by Guido van Rossum and first released in 1991."),
    ]
    out = rank_chunks("who created the python programming language", chunks, top_k=2, embedder=e, reranker=r)
    assert out[0].id == "ans"
