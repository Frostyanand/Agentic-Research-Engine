# Changelog

## Unreleased
- Skills: planner and writer read `registry/skills/<name>/SKILL.md` (default `deep-research`, `RESEARCH_SKILLS` to change or disable). Guidance only; hard rules stay in code.

## v0.3.0 — 2026-12-19
- Research protocol profiles `cloud` / `hybrid` / `local` (strong planner and writer, cheap or local page readers); `docs/RESEARCH_PROTOCOL.md`.
- Plan preview and editing: `POST /v1/plan`, `POST /v1/plan/revise` (strong planner applies the user's change request), `plan=[...]` on `/v1/research`.
- Second verification pass re-searches claims that failed citation checks, then confirms or removes them.
- Reasoning-model safety: empty replies retried with a bigger budget, planner retries, degraded plans flagged, 8k-token deep writer.
- Core activity lease lingers after the last job so results stay fetchable; runners detect lost jobs.
- BrowseComp runner (`browsecomp`), `bench --profile`, benchmarks and free-key guide.

## v0.2.0 — 2026-12-19
- `keys.toml` (gitignored): arrays of API keys per provider with round-robin, 429 cooldowns and 401/402/403 parking; env `X_API_KEY(S)`.
- Keyless public Parallel and Keenable search; per-provider circuit breakers and pacing; hedged fan-out and hedged evidence fetching; degraded results are never cached.
- Cloud-first LLM roles with per-call failover and per-role models; cloud-router URL auto-discovered; local model shared with the master.
- Core activity lease (no self-eviction mid-job), fast `/health`, async quick answers, memory-ready result export.
- Windows EcoQoS opt-out (3-4x faster ranking in the background service); ddgs fallback chain fixed.
- Deep writer no longer returns an empty report on reasoning models (bigger cap, retry, notes fallback).
- `bench` command and `docs/BENCHMARKS.md`, `docs/GAP_ANALYSIS.md`. 143 offline tests.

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
