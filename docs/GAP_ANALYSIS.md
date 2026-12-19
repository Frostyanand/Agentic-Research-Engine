# Agentic Research Engine — Gap analysis vs open-source and flagship deep research (2026-12-19)

What this engine does as well as the leaders, where it is behind, and what to do next, ordered by value for effort.
Measured results are in the README and in `docs/BENCHMARKS.md`.

## 1. How the flagships actually work (and what we already match)

| Capability | OpenAI / Gemini / Claude / Perplexity | This engine |
|---|---|---|
| Search backend | Own index or licensed index: Bing for ChatGPT (reported), own crawler + index for Perplexity, Google's own index for Gemini | Fan-out over 4 keyless engines + up to 7 keyed APIs with key pools, RRF merge, circuit breakers. **No own index** (gap G6). |
| Orchestration | Planner + parallel sub-agents + reflection (Anthropic: orchestrator-worker, +90% over single agent) | Same pattern: planner, parallel sub-question workers, supervisor reflect loop, budget, "beast mode" final write |
| Effort scaling | 3–10 tool calls for simple, 10+ subagents for complex | `quick` / `standard` / `deep` effort table, auto-classified |
| Reading | Headless browsing, scroll, click, follow links, PDFs | HTTP + stealth Chromium render, PDFs, same-site crawl. **No interactive browsing** such as clicking, forms or paginated tables (gap G4). |
| Evidence selection | Learned rankers, very long context | BM25 + embeddings + cross-encoder, MMR, freshness/domain priors; notes compress pages for 8K-context local models |
| Citations | Inline citations; Anthropic runs a separate citation agent | Inline `[n]` + **post-hoc verification of every cited claim** (lexical, embedding, LLM judge). Unsupported claims are marked. This is stronger than most open-source agents. |
| Models | RL-trained research models (o3/o4-based deep research, Gemini Deep Research, Tongyi DeepResearch-30B) | General chat models via cloud-router (Gemini Flash-Lite by default) or a local 9B. **No research-tuned model** (gap G2). |
| Clarification | OpenAI asks 1–3 clarifying questions before a deep run | None (gap G3) |
| Long horizon | Hundreds of searches; context management by summarising and dropping | Up to 300 pages, notes-based compression. Budget-capped at ~15 min (gap G5). |
| Data work | Code interpreter for tables, charts and numbers | None (gap G7) |
| Freshness | Live index | Live search; dates extracted; freshness boost for time-sensitive questions |
| Safety | Prompt-injection defences, source trust | Injection scoring + down-ranking + `<source>` isolation; memory receives results as S3 (external) |

## 2. Benchmarks the field uses (and where we stand)

| Benchmark | What it measures | Reported state of the art | This engine |
|---|---|---|---|
| SimpleQA-style lookups | Short factual questions | Search-augmented frontier systems answer the vast majority | Our 24-question set: quick 24/24 with a local 9B model |
| BrowseComp | Very hard multi-hop "needle" browsing | OpenAI Deep Research ≈ 51.5%; best open agents ~30–35% (DeepMiner-32B 33.5%, Marco-8B 31.4%) | **Not measured.** Our multi-hop questions are easy 2-hop. Expect far below 30% with a 9B / flash-lite model. |
| DeepResearch Bench (RACE + FACT) | Report quality + citation accuracy on 100 PhD-level tasks | Frontier DRAs score well above most open frameworks. Tongyi DeepResearch ≈ Perplexity DR; one open framework scored only 10.77 overall | **Not measured.** Citation verification should help FACT; RACE depends on the writer model. |

**Honest summary:** on everyday questions (facts, current events, versions, simple multi-hop, reports on mainstream topics) this engine performs like a good open-source deep research agent. The planner, worker and writer models are the limit: a local 9B, or Gemini Flash-Lite through the router. On BrowseComp-hard needles and PhD-level reports the flagships stay well ahead, mainly because of research-tuned models and owned indexes.

## 3. Gaps, ordered by value for effort

| # | Gap | Why it matters | What to do | Effort |
|---|---|---|---|---|
| G1 | **No standard benchmark numbers** | Can't compare honestly or catch regressions on hard queries | Add a BrowseComp-small subset (~50) and a DeepResearch-Bench-style FACT check to `evals/`; run nightly | S |
| G2 | **Writer/planner model strength** | Report depth and reasoning are bounded by Flash-Lite / 9B | Add a `research` routing list in cloud-router (strongest available model first, e.g. Gemini Pro / Claude / GPT class) and set `llm.cloud_model` to it for planner+writer only; keep cheap models for notes | S |
| G3 | **No clarifying questions** | Vague deep requests waste 5–15 min on the wrong angle | Before a deep job, the planner returns `needs_clarification` with 1–3 questions; the master asks the user, then starts the job | S |
| G4 | **No interactive browsing** | Some answers sit behind "load more", tabs, search boxes or paginated tables | Browser tool actions (click / fill / scroll) for a worker, limited to read-only navigation, with budget | M |
| G5 | **Long-horizon context management** | Runs over ~300 pages or ~15 min need rolling summaries, or the notes overflow | Rolling per-section summaries + "drop raw notes after summarising"; resumable jobs | M |
| G6 | **No own index / rate-limit ceiling** | Keyless engines throttle heavy users; flagships own their index | (a) keys in `keys.toml`; (b) self-hosted SearXNG; (c) persistent page store + local vector index of everything fetched, used as a first-tier "search" for repeat domains (docs, wikis), which also makes repeat research much faster | M |
| G7 | **No data analysis** | Questions like "compare these prices / compute growth" need arithmetic over tables | Sandboxed Python step (the dev-kit already has a sandbox) for table extraction and calculation, with cited inputs | M |
| G8 | **Claim corroboration score** | One source can be wrong; flagships weigh agreement | Per-claim count of independent supporting domains in the citation report, with low-corroboration claims flagged | S |
| G9 | **Streaming partial answers** | Users wait 30–60 s for a quick answer | Stream the writer output through SSE; the master shows it live | S |
| G10 | **Multimodal evidence** | Charts and tables in PDFs and images are ignored | Docling for PDF tables; optional vision model for figures | M |
| G11 | **Research-tuned local model** | A 9B general model plans and extracts poorly on hard tasks | When one fits 6 GB (a Tongyi-DeepResearch-class distilled model), add it as the local worker role | L |

## 4. Lessons from the experts already applied
- Parallel decomposition beats deeper sequential reasoning for latency (OPPO-style; Anthropic orchestrator-worker). Implemented as parallel sub-question workers, with shared in-flight fetches so workers don't duplicate pages.
- A budget with a forced final answer (Jina "beast mode") instead of runaway loops.
- Separate citation verification (Anthropic CitationAgent, NVIDIA AI-Q). Implemented, and stricter than most: numbers and names in a claim must appear in the cited evidence.
- Freshness-aware ranking and official-source preference. Without them even good models call outdated versions "latest", as the live tests showed with Python 3.14 vs 3.15.
- Scraped text is untrusted (memory poisoning / indirect injection research): isolation, injection scoring, S3 trust tier in memory.


## 5. Measured results (2026-12-19)

See `docs/BENCHMARKS.md`. Short version: quick answers 7-14 s warm; a 6-9 source standard report in ~100 s; deep reports
over 90-130 pages from 6-17 domains in 2-5 minutes with cloud models (previously 10-17 minutes local-only). Citation
verification keeps 60-85% of claims supported and marks the rest `(unverified)`. Against flagships the remaining gaps
are an own search index (they do not depend on throttled public engines), fine-tuned long-horizon agents (BrowseComp
level), and more keyed providers to reduce 429 stalls from the keyless ones (Wikipedia and Parallel throttled during
every deep run).
