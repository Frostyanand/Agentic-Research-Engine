"""Make results self-describing so a caller (the Jarvis master) can store them in memory as-is.

No dependency on the memory module: we only shape our own output. `memory_event` follows the Memory Fabric event
shape (role/kind/content/meta/idem_key) with `meta.source_url` set, which memory classifies as S3 external."""

from __future__ import annotations

import datetime as dt

from ..models import Answer, ContextPack, Freshness
from ..textutil import domain_of, sha1

TTL_DAYS = {"news": 1, "general": 30, "docs": 90, "reference": 365}
_REFERENCE = ("wikipedia.org", "britannica.com", "arxiv.org", "nature.com", "science.org", "nih.gov")
_DOCS_HINT = ("docs.", "developer.", "readthedocs", "learn.microsoft.com", "github.com", "/docs", "/documentation")


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def classify_freshness(question: str, urls: list[str], *, focus: str = "web", time_sensitive: bool = False) -> Freshness:
    if focus == "news":
        cls = "news"
    elif urls and sum(any(h in u for h in _DOCS_HINT) for u in urls) >= max(1, len(urls) / 2):
        cls = "docs"
    elif urls and not time_sensitive and sum(domain_of(u).endswith(_REFERENCE) for u in urls) >= max(1, len(urls) / 2):
        cls = "reference"
    else:
        cls = "general"
    days = TTL_DAYS[cls]
    if time_sensitive:
        days = min(days, 7)
    today = dt.date.today()
    return Freshness(ttl_class=cls, ttl_days=days, as_of=today.isoformat(),
                     valid_until=(today + dt.timedelta(days=days)).isoformat(), time_sensitive=time_sensitive)


def result_id(kind: str, question: str, urls: list[str]) -> str:
    """Stable for the same question + same sources on the same day (doubles as an idempotency key)."""
    basis = "|".join([kind, " ".join(question.lower().split()), dt.date.today().isoformat(), *sorted(urls)])
    return f"rs_{sha1(basis)[:16]}"


def confidence(report: dict, n_sources: int, n_domains: int) -> float:
    if not n_sources:
        return 0.0
    support = report.get("support_rate", 0.0) if report.get("claims") else 0.4
    breadth = min(1.0, n_domains / 3)
    return round(0.75 * support + 0.25 * breadth, 3)


def _memory_event(rid: str, tool: str, question: str, content: str, sources, fresh: Freshness, extra: dict) -> dict:
    urls = [s.url for s in sources]
    return {
        "role": "tool_result",
        "kind": "tool_result",
        "content": content,
        "idem_key": f"research-engine:{rid}",
        "meta": {"tool_name": tool, "result_id": rid, "question": question,
                 "source_url": urls[0] if urls else None, "source_urls": urls,
                 "sources": [{"n": s.n, "url": s.url, "title": s.title, "published": s.published,
                              "fetched_at": s.fetched_at} for s in sources],
                 "ttl_class": fresh.ttl_class, "valid_from": fresh.as_of, "valid_to": fresh.valid_until,
                 "origin": "research-engine", **extra},
    }


def _sources_text(sources) -> str:
    return "\n".join(f"[{s.n}] {s.title} - {s.url}" + (f" ({s.published[:10]})" if s.published else "") for s in sources)


def stamp_answer(a: Answer, *, focus: str = "web", time_sensitive: bool = False) -> Answer:
    urls = [s.url for s in a.sources]
    a.created_at = now_iso()
    a.result_id = result_id(a.mode, a.question, urls)
    a.freshness = classify_freshness(a.question, urls, focus=focus, time_sensitive=time_sensitive)
    a.confidence = confidence(a.citation_report, len(urls), len({domain_of(u) for u in urls}))
    content = f"Q: {a.question}\n\n{a.answer}\n\nSources:\n{_sources_text(a.sources)}"
    tool = "deep_web_research" if a.mode == "deep" else "web_answer"
    a.memory_event = _memory_event(a.result_id, tool, a.question, content, a.sources, a.freshness,
                                   {"confidence": a.confidence, "citation_report": {k: v for k, v in a.citation_report.items()
                                                                                    if k != "unsupported_claims"},
                                    "mode": a.mode})
    return a


def stamp_context(p: ContextPack, *, focus: str = "web", time_sensitive: bool = False) -> ContextPack:
    urls = [s.url for s in p.sources]
    p.created_at = now_iso()
    p.result_id = result_id("context", p.question, urls)
    p.freshness = classify_freshness(p.question, urls, focus=focus, time_sensitive=time_sensitive)
    num = {s.url: s.n for s in p.sources}
    body = "\n\n".join(f"[{num.get(c.url, '?')}] {c.text}" for c in p.chunks)
    p.memory_event = _memory_event(p.result_id, "web_context", p.question,
                                   f"Q: {p.question}\n\nEvidence:\n{body}\n\nSources:\n{_sources_text(p.sources)}",
                                   p.sources, p.freshness, {"mode": "context"})
    return p


__all__ = ["stamp_answer", "stamp_context", "classify_freshness", "result_id"]
