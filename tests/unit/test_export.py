import pytest

from research_engine.models import Answer, ContextPack, Source
from research_engine.research.export import classify_freshness, result_id, stamp_answer, stamp_context

pytestmark = pytest.mark.unit


def _answer():
    return Answer(question="Who created Python?", answer="Guido van Rossum [1].", mode="quick",
                  sources=[Source(n=1, url="https://en.wikipedia.org/wiki/Python", title="Python",
                                  fetched_at="2026-12-18T10:00:00Z")],
                  citation_report={"claims": 1, "supported": 1, "support_rate": 1.0})


def test_stamp_answer_memory_contract():
    a = stamp_answer(_answer())
    assert a.result_id.startswith("rs_") and len(a.result_id) == 19
    assert a.created_at.endswith("Z") and 0 < a.confidence <= 1
    ev = a.memory_event
    assert ev["role"] == "tool_result" and ev["idem_key"] == f"research-engine:{a.result_id}"
    assert ev["meta"]["source_url"] == "https://en.wikipedia.org/wiki/Python"
    assert ev["meta"]["sources"][0]["fetched_at"] == "2026-12-18T10:00:00Z"
    assert ev["meta"]["valid_to"] == a.freshness.valid_until and "Guido" in ev["content"]
    assert a.freshness.ttl_class == "reference"


def test_result_id_stable_and_sensitive():
    assert result_id("quick", "Who  created Python?", ["b", "a"]) == result_id("quick", "who created python?", ["a", "b"])
    assert result_id("quick", "q", ["a"]) != result_id("quick", "q", ["b"])


def test_freshness_classes():
    assert classify_freshness("x", ["https://a.com"], focus="news").ttl_days == 1
    assert classify_freshness("x", ["https://docs.python.org/3/"]).ttl_class == "docs"
    t = classify_freshness("latest version", ["https://en.wikipedia.org/x"], time_sensitive=True)
    assert t.ttl_class == "general" and t.ttl_days == 7


def test_stamp_context():
    p = stamp_context(ContextPack(question="q", sources=[Source(n=1, url="https://a.com")]))
    assert p.result_id and p.memory_event["meta"]["tool_name"] == "web_context"
