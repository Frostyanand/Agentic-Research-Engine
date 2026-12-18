# Research Engine HTTP API

Base URL: `http://127.0.0.1:11470`. Through Jarvis Core: `http://127.0.0.1:11440/modules/research-engine/<path>`. Core wakes the module on demand.
All bodies are JSON. `focus` ∈ `web | news | academic | code | discussion | wiki`. `time_range` ∈ `day | week | month | year | null`.

| Method & path | Body | Returns |
|---|---|---|
| `GET /health` | – | `{ok, version, llm:{local,cloud}, providers[], browser, cache, ranking}` |
| `POST /v1/search` | `{query, max_results=10, focus, time_range, providers?}` | `SearchResponse{query, hits[{url,title,snippet,published,providers,score}], errors{provider:msg}, providers_used[], cached}` |
| `POST /v1/fetch` | `{url, render="auto"\|"never"\|"always", max_chars=60000}` | `FetchResult{url, final_url, ok, status, title, text(markdown), published, via:"http"\|"browser"\|"cache", error}` |
| `POST /v1/crawl` | `{url, max_pages=20, max_depth=2, same_domain=true, include?[regex], query?, max_chars=20000}` | `{start_url, ok, pages[FetchResult]}` |
| `POST /v1/context` | `{question, focus, time_range, max_sources=8, max_chunks=12}` | `ContextPack{question, queries[], chunks[{id,url,title,text,score,published,flags}], sources[{n,url,title,quote,published}], stats, errors}`. **No LLM needed.** |
| `POST /v1/answer` | `{question, messages?[{role,content}], focus, time_range, max_sources=8}` | `Answer{question, answer(markdown with [n]), sources[], mode, stats, citation_report, warnings[]}`. Returns `503 {error:"llm_unavailable", context: ContextPack}` when no LLM is reachable |
| `POST /v1/research` | `{question, depth="auto"\|"quick"\|"standard"\|"deep", focus, time_range, max_pages?, max_seconds?, wait=false, wait_seconds=600}` | `{job_id, state}`, or the full `JobStatus` when `wait=true` |
| `GET /v1/jobs/{id}?events=50` | – | `JobStatus{id, state:queued\|running\|done\|error\|cancelled, progress 0..1, events[], result: Answer, error}` |
| `GET /v1/jobs/{id}/events` | – | Server-Sent Events: `plan, search, fetch, notes, reflect, budget, write, verify, done, error, ping` |
| `POST /v1/jobs/{id}/cancel` | – | `{cancelled: bool}` |
| `POST /v1/admin/shutdown` | – | `{ok}` |

`citation_report` = `{claims, supported, unsupported, unverified, uncited_sentences, support_rate, unsupported_claims[]}`.
Claims whose citation fails verification get their `[n]` removed and are marked `*(unverified)*` in the answer text.

## Master / memory integration

The research engine never calls the Memory Fabric, and memory never calls the research engine. The **master agent** connects them: it checks memory first, researches the gaps here, then stores the result. To make that a copy-paste step, every `Answer` (from `/v1/answer` and `/v1/research`) and every `ContextPack` (from `/v1/context`) is self-describing:

| Field | Meaning |
|---|---|
| `result_id` | `rs_<16 hex>`. Stable for the same question + same sources on the same day. Use it as the idempotency key. |
| `created_at` | ISO-8601 UTC time the result was produced |
| `question`, `answer` | Original question; markdown answer with `[n]` citations (`Answer` only) |
| `sources[]` | `{n, url, title, quote, published, fetched_at}`. `quote` is the leading evidence passage. `fetched_at` is when the page was actually read (cache hits keep the original time). |
| `citation_report` | `{claims, supported, unsupported, unverified, uncited_sentences, support_rate, unsupported_claims[]}` |
| `confidence` | 0..1 = 0.75 × citation support rate + 0.25 × source breadth (distinct domains, saturating at 3) (`Answer` only) |
| `freshness` | `{ttl_class: news\|general\|docs\|reference, ttl_days, as_of, valid_until, time_sensitive}`. TTL days: news 1, general 30, docs 90, reference 365, capped at 7 when the question is time-sensitive. |
| `memory_event` | A ready Memory Fabric event (shape from memory `docs/IMPLEMENTATION_PLAN.md` §8, §9.3). POST it as-is to a stream. |

`memory_event`:

```json
{
  "role": "tool_result", "kind": "tool_result",
  "content": "Q: <question>\n\n<answer with [n]>\n\nSources:\n[1] <title> - <url> (<published>)",
  "idem_key": "research-engine:rs_9f1c2a...",
  "meta": {
    "tool_name": "web_answer | deep_web_research | web_context",
    "result_id": "rs_9f1c2a...", "question": "...", "origin": "research-engine",
    "source_url": "<first source url>", "source_urls": ["..."],
    "sources": [{"n": 1, "url": "...", "title": "...", "published": "...", "fetched_at": "..."}],
    "ttl_class": "general", "valid_from": "2026-12-18", "valid_to": "2027-01-17",
    "confidence": 0.93, "citation_report": {"claims": 9, "supported": 9, "support_rate": 1.0}, "mode": "quick | deep"
  }
}
```

Notes for the master:
- Because `meta.source_url` is set and `tool_name` is a web tool, memory stamps the event **S3 external**. It can only become `world_fact`/reference items, never rules, preferences or profile facts. This matches the prompt-injection model on both sides.
- Use `freshness.valid_until` / `meta.valid_to` to decide when a stored answer is stale and must be re-researched. Re-asking the same question on a later day produces a new `result_id`.
- `content` can exceed memory's 1,500-char inline limit for deep reports. Memory then stores a stub plus a blob, which is expected. Store `/v1/context` packs only when the raw evidence itself is worth keeping.

## Sharing the local model with the master (6 GB VRAM)

- With `llm.local_model = "auto"` (the default) the engine reads the master's `app/runtime.json` (`modes.command`: `tag`, `num_ctx`, `models_dir`). It acquires its Core lease with exactly those values, the default KV cache and `runtime_preference: "auto"`. Core's warm-worker fast path then returns the master's running Ollama worker (`"reused": true`) instead of starting a second copy, since two 9B copies do not fit 6 GB.
- **Turn-taking:** that worker runs `num_parallel = 1`, so master and research calls queue. The engine keeps its lease at **priority 30**, below the master's 70 and live voice's 95+, and keeps `local_concurrency = 1`. The master should hand deep research off as an async job (`POST /v1/research`, then follow `/v1/jobs/{id}/events`) and wait, rather than chatting through the same model in parallel, so contention stays low. Switching between the two callers drops Ollama's prompt cache. That re-prefill cost is accepted.
- Verified by `tests/live/test_live_shared_model.py`: a master-style lease plus a research run leaves exactly one Ollama worker in `GET /v1/leases`.
