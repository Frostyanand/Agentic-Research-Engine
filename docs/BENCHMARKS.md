# Benchmarks (2026-12-19)

Laptop: i7-13700HX, RTX 4050 6 GB, Windows 11. Keyless search only (no paid keys configured), cloud LLM through the
Jarvis cloud-router (writer/planner `openai/gpt-oss-120b`, worker/verifier `qwen/qwen3.8-27b`). Run with
`python -m research_engine.cli bench` against the running service. "Cites" = claims whose citation passed verification.

## Depth ladder (research engine alone)

| Case | Mode | Wall | Pages read | Sources / domains | Cites verified |
|---|---|---|---|---|---|
| Capital of Australia | quick | 7 s | 12 | 3 / 3 | 4/4 |
| Latest Python version | quick | 7 s | 12 | 3 / 2 | 1/1 |
| Brave API vs Tavily | quick | 7 s | 11 | 3 / 3 | 5/8 |
| Brave API vs Tavily | standard | 102 s | 26 | 9 / 9 | 15/20 |
| Solid-state batteries 2026 | deep | 272 s | 127 | 15 / 15 | 17/25 |
| AI regulation 2026 (EU/US/China) | deep | 282 s | 111 | 14 / 12 | 23/27 |
| SearXNG vs Brave vs Tavily vs Exa | deep | 128 s | 92 | 6 / 6 | 15/25 |

Warm quick answers are 7-14 s; cold ones 15-40 s depending on how many search engines throttle.

## Master end to end (real local master model, engine, cloud-router up)

10 cases through the master's research tool loop: chosen tool correct 9/10, content correct 10/10, no fabricated
research results. Chit-chat, math and code never touch the engine. Quick lookups 37-72 s total. A deep report ran in
the background (259 s, 9 sources / 7 domains, 110 pages) and was posted back as a follow-up message without blocking
the master. The one miss: a multi-hop question the model answered from memory (correctly) instead of researching.

## What the first measurements found (all fixed)

- Windows 11 EcoQoS throttled the hidden service: ranking 21-31 s -> ~5 s after opting out (retrieval 25-40 s -> 9-12 s).
- Core evicted the engine mid-job: it now holds a zero-VRAM activity lease for any in-flight request or job.
- That lease named the engine as its own worker, so Core killed the engine on every release. It no longer does.
- A reasoning-model writer could spend its whole output cap thinking and return an empty report after 112 pages read:
  cloud writers get a larger cap, empty output is retried, then falls back to the gathered notes.
- ddgs no longer has google/bing backends; the fallback chain was updated.
