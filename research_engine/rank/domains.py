"""Domain quality priors: primary/official/reference sources up, content farms and walled gardens down."""

from __future__ import annotations

import re

from ..textutil import domain_of

HIGH = {
    "wikipedia.org": 0.25, "arxiv.org": 0.25, "github.com": 0.15, "docs.python.org": 0.25, "python.org": 0.2,
    "nature.com": 0.25, "science.org": 0.25, "nih.gov": 0.25, "who.int": 0.25, "europa.eu": 0.2, "un.org": 0.2,
    "reuters.com": 0.2, "apnews.com": 0.2, "bbc.co.uk": 0.15, "bbc.com": 0.15, "nytimes.com": 0.1,
    "theguardian.com": 0.1, "ft.com": 0.1, "economist.com": 0.1, "stackoverflow.com": 0.1, "mozilla.org": 0.2,
    "microsoft.com": 0.1, "learn.microsoft.com": 0.2, "developer.apple.com": 0.2, "openai.com": 0.1,
    "anthropic.com": 0.1, "ai.google.dev": 0.1, "huggingface.co": 0.1, "acm.org": 0.2, "ieee.org": 0.2,
    "britannica.com": 0.15, "semanticscholar.org": 0.15, "pubmed.ncbi.nlm.nih.gov": 0.25, "sec.gov": 0.25,
}
LOW = {
    "pinterest.com": -0.6, "quora.com": -0.15, "facebook.com": -0.4, "instagram.com": -0.5, "tiktok.com": -0.5,
    "linkedin.com": -0.2, "x.com": -0.2, "twitter.com": -0.2, "scribd.com": -0.3, "coursehero.com": -0.5,
    "chegg.com": -0.5, "brainly.com": -0.5, "answers.com": -0.4, "grokipedia.com": -0.1,
}
BLOCKED = {"pinterest.com", "instagram.com", "tiktok.com", "facebook.com", "coursehero.com", "chegg.com"}
_GOV_EDU = re.compile(r"\.(gov|edu|mil|ac\.[a-z]{2}|gov\.[a-z]{2}|edu\.[a-z]{2})$")


def _match(domain: str, table: dict[str, float]) -> float | None:
    parts = domain.split(".")
    for i in range(len(parts) - 1):
        cand = ".".join(parts[i:])
        if cand in table:
            return table[cand]
    return None


def domain_prior(url: str) -> float:
    d = domain_of(url)
    v = _match(d, HIGH)
    if v is not None:
        return v
    v = _match(d, LOW)
    if v is not None:
        return v
    if _GOV_EDU.search(d):
        return 0.2
    if d.startswith("docs.") or d.startswith("developer.") or ".readthedocs." in d:
        return 0.15
    return 0.0


def is_blocked(url: str) -> bool:
    d = domain_of(url)
    return any(d == b or d.endswith("." + b) for b in BLOCKED)
