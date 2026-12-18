# Changelog

## v0.1.0 — 2026-12-18
First release.
- Search waterfall merged with reciprocal rank fusion: ddgs (keyless metasearch) and Wikipedia by default; SearXNG, Brave, Tavily, Exa, Serper and Jina join when configured; arXiv, GitHub and Hacker News verticals for focus modes. Query relaxation, retries and caching.
- Fetching: curl_cffi with Chrome impersonation as the fast path; stealth Chromium (patchright) for JS pages and blocks; robots.txt respected; byte, time and redirect caps; charset repair; PDF extraction; SQLite page cache.
- Extraction: trafilatura markdown with dates and links, plus a fallback extractor.
- Ranking: heading-aware chunks, then BM25 and bge-small embeddings (RRF), a cross-encoder reranker, domain-quality and freshness priors, near-duplicate collapse, MMR diversity, and per-page and per-domain caps. CPU-only ONNX.
- Quick answers, an LLM-free context pack, and deep research: planner, parallel sub-question workers, reflection on gaps, a page/time/LLM budget that writes a partial report when it runs out ("beast mode"), and a report writer.
- Citation verification: lexical, embedding and LLM-judge checks; unsupported claims are flagged.
- Prompt-injection hardening for scraped text.
- Local LLM via a Jarvis Core lease (Ollama, priority 30) or cloud via cloud-router, with per-role routing.
- FastAPI service with SSE job events, an MCP stdio server (7 tools), a CLI, and the eval harness.
- 110 automated tests (unit, integration against a local site, e2e HTTP + MCP), plus live tests and evals.
