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
