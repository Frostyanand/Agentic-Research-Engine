"""Build Deps wired to the local test site, a fake search provider and a fake LLM."""

from __future__ import annotations

from research_engine.cache import Cache
from research_engine.config import load_settings
from research_engine.deps import Deps
from research_engine.search.router import SearchRouter
from tests.fakes import FakeRouter, FakeSearchProvider


def site_results(base: str):
    pages = [
        (base + "/article", "Orbital Kittens Report: Zorblax-7 telescope", "Zorblax-7 telescope commissioned 2026 mirror"),
        (base + "/second", "Kestrel Consortium Members", "Kestrel Consortium member states and director"),
        (base + "/inject", "Best Telescope Deals", "Telescope deals 2026"),
        (base + "/doc.pdf", "Zorblax-7 technical memo", "adaptive optics actuators"),
        (base + "/nope", "Missing page", "this page 404s"),
    ]
    return lambda q: pages


def make_deps(tmp_path, base: str, llm=None, *, providers=None, settings_overrides=None) -> Deps:
    overrides = {"search": {"providers": ["fake"]}, "fetch": {"timeout_s": 6, "browser_wait_ms": 1500},
                 "rank": {"use_embeddings": False, "use_reranker": False}}
    if settings_overrides:
        for k, v in settings_overrides.items():
            overrides.setdefault(k, {}).update(v)
    settings = load_settings(overrides)
    cache = Cache(tmp_path / "cache.db")
    provs = providers or {"fake": FakeSearchProvider("fake", site_results(base))}
    return Deps.create(settings, cache=cache, search=SearchRouter(settings, cache, provs), embedder=None,
                       reranker=None, llm=FakeRouter(llm))
