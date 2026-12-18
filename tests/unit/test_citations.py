import pytest

from research_engine.models import Chunk, Source
from research_engine.research.citations import cited_numbers, renumber, split_claims, verify_citations
from tests.fakes import FakeLLM

pytestmark = pytest.mark.unit

SOURCES = [Source(n=1, url="https://a.com", title="A"), Source(n=2, url="https://b.com", title="B"),
           Source(n=3, url="https://c.com", title="C")]
CHUNKS = [Chunk(id="a", url="https://a.com", text="The Zorblax-7 telescope has an 11.3 metre primary mirror."),
          Chunk(id="b", url="https://b.com", text="The project cost 2.4 billion euros funded by nine states."),
          Chunk(id="c", url="https://c.com", text="Unrelated text about bananas.")]


def test_out_of_range_citation_removed():
    text, srcs = renumber("Mirror is 11.3 m [1][7]. Cost was 2.4bn [9].", SOURCES)
    assert "[7]" not in text and "[9]" not in text and text.startswith("Mirror is 11.3 m [1].")
    assert [s.n for s in srcs] == [1]


def test_renumber_compacts():
    text, srcs = renumber("Cost [2]. Mirror [3, 2]. Again [2].", SOURCES)
    assert text == "Cost [1]. Mirror [2][1]. Again [1]."
    assert [(s.n, s.url) for s in srcs] == [(1, "https://b.com"), (2, "https://c.com")]


def test_split_claims_and_numbers():
    claims = split_claims("# Heading\nIt is big [1]. It cost a lot [2].\n- Bullet one [1]\n|---|---|")
    assert claims == ["It is big [1].", "It cost a lot [2].", "- Bullet one [1]"]
    assert cited_numbers("x [1, 3] y [2]") == {1, 2, 3}


async def test_supported_claim_kept():
    text, rep = await verify_citations("The Zorblax-7 has an 11.3 metre primary mirror [1].", SOURCES, CHUNKS)
    assert rep["supported"] == 1 and "[1]" in text


async def test_unsupported_claim_flagged_by_judge():
    llm = FakeLLM([("decide whether", '{"verdicts": [{"id": 0, "supported": false}]}')])
    text, rep = await verify_citations("The telescope was built on the Moon by NASA in 1999 [3].", SOURCES, CHUNKS, llm)
    assert rep["unsupported"] == 1 and "[3]" not in text and "*(unverified)*" in text


async def test_doubtful_without_llm_is_unverified():
    _, rep = await verify_citations("NASA built it on the Moon [3].", SOURCES, CHUNKS, None)
    assert rep["unverified"] == 1 and rep["unsupported"] == 0


@pytest.mark.parametrize("raw,expected", [
    ("Apache 2.0【2†L1-L4】【3†L5】.", "Apache 2.0[1][2]."),
    ("Apache 2.0 [2†source].", "Apache 2.0 [1]."),
    ("Apache 2.0[^2].", "Apache 2.0[1]."),
    ("Apache 2.0 [source 3].", "Apache 2.0 [1]."),
    ("Apache 2.0 [2-3].", "Apache 2.0 [1][2]."),
])
def test_alternative_citation_styles(raw, expected):
    text, srcs = renumber(raw, SOURCES)
    assert text == expected and srcs
