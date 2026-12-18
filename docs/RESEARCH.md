# Jarvis Web Research Engine — Research & Build Plan (2026-12-18)

Goal: give every Jarvis agent (local Ollama models via Core, cloud models via `cloud-router`, and CLI agents) one shared ability to search the live web, read many pages, and turn what it finds into a cited answer. The point is that answers stop being limited to what the model knew when it was trained.

---

## 1. How ChatGPT, Gemini and Claude do it

None of the three publishes its exact internals. What is public (Anthropic's engineering write-up, OpenAI and Google product docs, and open reference designs such as NVIDIA's AI-Q blueprint) describes the same pipeline:

1. **Decide whether to search.** Quick questions get one or two searches. "Deep research" mode runs a long multi-step job instead.
2. **Plan.** A lead model breaks the question into sub-questions, a report outline and a set of search queries.
3. **Fan out in parallel.** Worker agents each own one sub-question. Each one runs searches, picks URLs and fetches pages. Anthropic's Research feature uses an orchestrator with parallel subagents and reported **+90% on its internal eval** over a single agent. It also costs **~15× the tokens of a chat**.
4. **Read and compress.** Pages are rendered, cleaned to markdown, cut into chunks and ranked. Each worker returns condensed findings with source URLs, not raw pages. This keeps the lead model's context small.
5. **Reflect and loop.** The lead model looks for gaps and contradictions, then issues new queries. It stops when coverage is good enough or a budget runs out.
6. **Write, then check citations.** A writer produces the report. A separate citation pass maps each claim to the exact source passage and drops anything unsupported.
7. **Scale effort to the question.** Anthropic's guideline is 1 agent with 3–10 tool calls for a simple fact, 2–4 subagents with 10–15 calls each for a comparison, and 10+ subagents for complex research.

The vendors' real edge is **infrastructure**: their own search index (Google, Bing, Brave-like), fast rendering at scale, and anti-bot handling. The agent loop itself is well understood and can be copied.

---

## 2. The building blocks (state as of Dec 2026)

### 2a. Search: where URLs come from
| Option | Type | Notes |
|---|---|---|
| **SearXNG** | Self-hosted metasearch, free | Queries Google, Bing, DDG, Brave, Wikipedia, arXiv, GitHub and more at once. Used by almost every local research project. **Catch for Jarvis:** it is Linux-first, so on Windows it needs Docker or WSL, which breaks your no-global-installs rule. Public engines also rate-limit heavy use. |
| **Brave Search API** | Own independent index | About $5 per 1k requests; a card is now needed even for the free credit. Scored top on result quality in independent tests. |
| **Tavily** | Agent-oriented search + extract | 1,000 free credits/month. The default in LangChain and GPT-Researcher. Returns content that is ready for an LLM. |
| **Exa** | Neural/semantic search | Best for "find pages *like* this" and research discovery. About $7 per 1k. Can return page text inline. |
| **Firecrawl /search** | Search + scrape in one call | Strong all-rounder. Search **does not work when self-hosted**. |
| Jina `s.jina.ai`, Serper, SerpAPI | Cheap SERP wrappers | Useful as fallbacks. |

**Recommendation:** use a **provider waterfall**, the same pattern your `cloud-router` already uses for LLMs. Order: SearXNG if it is running, then Brave, then Tavily, then Exa, then DuckDuckGo HTML as the free last resort. Merge and deduplicate the results. Benchmarks disagree with each other, so test on your own queries.

### 2b. Fetching and rendering pages
| Tool | Why |
|---|---|
| **Crawl4AI** (Apache-2.0, ~86k★, v0.9.x Oct 2026) | Python with a Playwright headless browser. Outputs markdown ready for an LLM, does BM25/"fit markdown" pruning, deep crawls (BFS/DFS/best-first), and has a built-in MCP server since v0.8. **It installs with `uv`, so it fits Jarvis's portable model.** This is the main recommendation. |
| **Firecrawl** (AGPL, self-host) | Very good output, but self-hosting needs Docker, Postgres and Redis. It can also fall back to the vendor cloud unless `FIRECRAWL_CLOUD=off`. Better used as a paid cloud fallback than self-hosted on Windows. |
| **httpx + curl_cffi** | Fast path. Fetch without a browser first (most pages are static) and launch Chromium only when the page needs JavaScript. This alone cuts latency 5–10×. |
| **Anti-bot tier:** **nodriver** (did best in an independent 2026 benchmark against 31 Cloudflare targets; AGPL), **Patchright** (a Playwright-compatible patch, so it drops into Crawl4AI), Camoufox (strong but its maintenance has been patchy, so pin the version) | Use only as a fallback for blocked pages. Respect robots.txt and site terms. Don't build CAPTCHA solving. |

### 2c. Extracting the content
- **Trafilatura**: fast, accurate main-text extraction from static HTML. Use it on the fast path.
- **Crawl4AI fit-markdown**: for pages rendered in a browser.
- **Docling** or **PyMuPDF4LLM**: for PDFs, papers and filings that search turns up.
- **Jina Reader** (`r.jina.ai/<url>`): a zero-setup cloud fallback.

### 2d. Ranking: deciding what the model actually reads
This step makes the biggest difference for **local** models with an 8–32k context.
- Split pages into chunks of about 500–800 tokens.
- Score chunks with a cheap **BM25** pass first, then **embeddings** (`bge-m3` or `nomic-embed-text` through your Core-leased Ollama), then a **cross-encoder reranker** (`bge-reranker-v2-m3`, about 600 MB and fine on CPU) for the top ~50.
- Feed only the top-k chunks to the model, each with its URL and title.

### 2e. Open-source agents worth studying or borrowing from
| Repo | What to take from it |
|---|---|
| **LearningCircuit/local-deep-research** (MIT) | The leading **fully local** research agent: Ollama + SearXNG, iterative research strategies, citation handling, its own benchmarks. The closest match to what you want. Read its strategy code. |
| **assafelovic/gpt-researcher** (Apache-2.0, most stars) | Planner → parallel researchers → publisher. Supports many retrievers (Tavily, SearXNG, Brave, Exa…), works with Ollama, and ships an MCP server. Its retriever layer is easy to borrow. |
| **langchain-ai/open_deep_research** (MIT, LangGraph) | Clean supervisor/researcher graph that lets you swap models and search tools. Good reference for the reflect-and-loop control flow. |
| **ItzCrazyKns/Vane** (formerly Perplexica, MIT) | A Perplexity-style answer UI on SearXNG with Ollama support. Good for quick "search and answer" mode. |
| **bytedance/DeerFlow**, **stanford-oval/STORM** | Multi-agent deep research (DeerFlow) and outline-first, Wikipedia-style long reports (STORM). |
| **unclecode/crawl4ai** | The fetch layer (see 2b). |

**Verdict:** don't adopt any of these whole. Each brings its own runtime, its own UI and assumptions that clash with Core's leasing. **Build a thin Jarvis module that reuses their libraries** (Crawl4AI, Trafilatura, GPT-Researcher's retriever ideas, local-deep-research's strategies) and runs on your existing Core and cloud-router.

---

## 3. Proposed Jarvis design: a `research-engine` module

It is a new independent repo, registered in `modules/modules.json` like the others:

```jsonc
{
  "id": "research-engine",
  "domain": "web-research",
  "service": { "startup": "on_demand", "port": 11470, "health_path": "/health",
               "idle_ttl_sec": 600, "min_ram_mb": 1024, "requires_gpu": false }
}
```
Python, set up with `core\toolchain\uv.exe` in a `.venv`, with `playwright install chromium` placed inside the module folder. It wakes through Core (`/modules/research-engine/...`), and its caches live in `workspaces/research-engine/`.

### Layers
```
          ┌──────────── MCP (stdio) + HTTP via Core proxy ─────────────┐
 tools:   web_search · fetch_url · crawl_site · quick_answer · deep_research(job)
          └────────────────────────────┬───────────────────────────────┘
 Orchestrator (deep mode)              │
   plan → fan-out sub-questions (asyncio, N workers) → reflect/gap-check → loop → write → cite-verify
                                       │
 Search waterfall: SearXNG? → Brave → Tavily → Exa → DDG-html   (merge, dedupe, domain diversity)
 Fetch: httpx/curl_cffi ─(JS/blocked?)→ Crawl4AI+Playwright ─(still blocked?)→ Patchright/nodriver
 Extract: Trafilatura | Crawl4AI fit-md | Docling (PDF)
 Rank: BM25 → embeddings (Core Ollama lease) → bge-reranker → top-k chunks w/ URL
 Store: SQLite (FTS5 + sqlite-vec) in workspaces/research-engine — URL cache w/ TTL, chunk store, job state
 LLM calls: Core lease (local) or cloud-router route_chat (cloud) — chosen per step
```

### The key decisions that make it work well (not just on paper)
1. **Two modes.** `quick_answer` does 1 round of 3–5 queries and 5–10 pages, taking about 10–20 s. `deep_research` is an async job: plan, 3–8 parallel sub-agents, 2–4 reflection loops, 50–300 pages, taking minutes, with progress events. Agents choose the mode from how complex the question is (Anthropic's scaling rule).
2. **Split models by step.** Planning, reflection and the final write need a strong model, so use cloud through cloud-router. Per-page summarising and extraction runs **many times and cheaply**, so use a local 7–14B on Core. This keeps cost sane while hundreds of pages are processed.
3. **Map-reduce for small contexts.** Each worker condenses its pages into a "findings + quotes + URLs" note of ≤1k tokens. Only those notes reach the lead model. This is how local models can handle hundreds of pages.
4. **Citations are verified, not just requested.** Every claim in the final answer carries a `[n]` that points to a stored chunk. A final pass checks that the chunk supports the claim (a cheap entailment check with the local model) and drops or flags anything that fails.
5. **Speed.** Fetch concurrently (20–50 in flight, with per-domain limits), browser only when needed, and an aggressive URL cache in SQLite (news 1 h, docs 7 d). The same URL is never fetched twice in a job.
6. **Freshness and source quality.** Add `time_range` and `site:` operators to queries. Weight domains (official docs, primary sources and papers above SEO farms) and enforce domain diversity in the top-k.
7. **Safety.** Treat scraped text as untrusted data. Wrap it in delimiters, strip instructions out of tool context, and never let page text call tools. Prompt injection from web pages is the main security risk for an agent that browses.
8. **Integration points.**
   - **Local agents and Jarvis master:** call MCP `deep_research` / `quick_answer`, or `POST /modules/research-engine/v1/research`.
   - **Cloud-router:** add a `route_chat` flag `web: auto|on|off`. When it is on, the router calls `quick_answer` first and injects the cited context into the prompt, so every cloud model gets grounding.
   - **OpenCode / CLI agents:** register the module's MCP server alongside their built-in search. Claude Code and Gemini CLI already have web search, but this one adds deep crawl, local cache and a shared memory.
   - **Core:** a `gpu-slot` or `ollama` lease at low priority (e.g. 30), so research never takes VRAM away from live voice (P0).

### Build order (each step usable on its own)
1. `web_search` (waterfall) + `fetch_url` (httpx → Crawl4AI) + Trafilatura, exposed as MCP. **Agents can already browse at this point.**
2. Chunking + BM25 + reranker + SQLite cache → `quick_answer` with citations.
3. `deep_research` orchestrator (plan / fan-out / reflect / write / cite-verify) as a background job with `/v1/jobs/{id}` progress events.
4. Cloud-router `web: auto` grounding hook.
5. Anti-bot fallback tier, PDF/Docling, optional SearXNG (Docker/WSL) when available.
6. A small eval set (20–30 questions with known recent answers) to tune queries and budgets. Without one, "works well" can't be checked.

### Budget defaults to start with
| | quick | deep |
|---|---|---|
| queries | 3–5 | 15–60 |
| pages fetched | 5–10 | 50–300 |
| loops | 1 | 2–4 |
| wall time | ~15 s | 3–15 min |
| search cost (paid APIs) | ~$0.02 | ~$0.10–0.40 |

---

## Sources
- Anthropic: How we built our multi-agent research system — https://www.anthropic.com/engineering/multi-agent-research-system
- NVIDIA AI-Q Deep Researcher architecture — https://docs.nvidia.com/aiq-blueprint/2.1.0/architecture/agents/deep-researcher.html
- Deep Research survey (arXiv 2508.12752) — https://arxiv.org/html/2508.12752v1
- Local deep research tools compared — https://vdf.ai/blog/local-deep-research/ · https://rohitraj.tech/notes/best-open-source-deep-research-agent-self-host-2026 · https://www.digitalapplied.com/blog/open-source-deep-research-agents-2026-guide
- Search API comparisons — https://cloro.dev/blog/best-search-api/ · https://www.firecrawl.dev/blog/best-free-web-search-apis · https://exa.ai/blog/best-free-web-search-apis · https://xerj.org/compare/tavily-alternatives-2026
- Crawl4AI / Firecrawl self-host notes — https://contabo.com/blog/firecrawl-alternatives/ · https://dev.to/grove_chatforest/the-crawl4ai-mcp-server-the-most-popular-crawler-goes-llm-native-2bpg · https://dataimpulse.com/blog/firecrawl-self-hosted/
- Anti-bot benchmark 2026 — https://ianlpaterson.com/blog/anti-detect-browser-benchmark-patchright-nodriver-curl-cffi/ · https://scrapfly.io/blog/posts/best-stealth-browsers
- Vane (ex-Perplexica) — https://korben.info/en/vane-perplexica-new-name.html
- HTML→markdown preprocessing — https://dev.to/rosgluk/html-preprocessing-for-llms-3mk8

*Star counts, versions and prices come from secondary sources as of Dec 2026. Check them on the repos and pricing pages before you depend on them.*
