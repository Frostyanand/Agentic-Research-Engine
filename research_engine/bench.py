"""Depth benchmark: how the engine scales from a trivial lookup to large multi-site research.

    RESEARCH.bat bench [--url http://127.0.0.1:11470] [--only id,id]

Runs each case against the running HTTP service (quick via /v1/answer, standard/deep via /v1/research jobs) and
records wall time, pages read, sources, distinct domains, verified citations and report size. Writes
<workspace>/evals/<ts>-bench.json and prints a table. Cases run one at a time so timings don't interfere."""

from __future__ import annotations

import json
import time
from urllib.parse import urlsplit

import httpx

from . import paths

CASES = [
    {"id": "simple-fact", "mode": "quick", "q": "What is the capital of Australia?", "must": ["canberra"]},
    {"id": "fresh-version", "mode": "quick", "q": "What is the latest stable version of Python and when was it released?",
     "must": ["3.15"]},
    {"id": "compare-quick", "mode": "quick",
     "q": "What are the main differences between the Brave Search API and Tavily for AI agents?", "must": ["tavily"]},
    {"id": "compare-standard", "mode": "standard",
     "q": "What are the main differences between the Brave Search API and Tavily for AI agents?", "must": ["tavily"]},
    {"id": "batteries-deep", "mode": "deep", "max_pages": 150,
     "q": "Comprehensive report on the commercialization status of solid-state batteries in 2026: leading companies, "
          "announced production timelines, energy density figures, and the remaining manufacturing challenges.",
     "must": ["solid"]},
    {"id": "ai-regulation-deep", "mode": "deep", "max_pages": 150,
     "q": "In-depth analysis of AI regulation in 2026: EU AI Act implementation milestones that took effect, US federal "
          "and state AI laws, and China's AI rules - what changed in 2026 and what obligations now apply to "
          "general-purpose model providers.", "must": ["ai act"]},
]


def _summ(ans: dict, wall: float, case: dict) -> dict:
    srcs = ans.get("sources") or []
    rep = ans.get("citation_report") or {}
    st = ans.get("stats") or {}
    text = (ans.get("answer") or "").lower()
    return {"id": case["id"], "mode": case["mode"], "wall_s": round(wall, 1), "ok": all(m in text for m in case["must"]),
            "pages": st.get("pages_fetched"), "sources": len(srcs),
            "domains": len({urlsplit(s["url"]).hostname for s in srcs}),
            "claims": rep.get("claims"), "supported": rep.get("supported"), "support_rate": rep.get("support_rate"),
            "sub_questions": len(st.get("sub_questions") or []) or None, "llm_calls": st.get("llm_calls"),
            "answer_chars": len(ans.get("answer") or ""), "llm": st.get("llm"), "warnings": ans.get("warnings"),
            "answer": ans.get("answer")}


def _ensure_up(base: str) -> None:
    """If Jarvis Core evicted the on-demand engine between cases, ask Core to wake it again."""
    try:
        httpx.get(base + "/health", timeout=5)
        return
    except httpx.HTTPError:
        pass
    try:
        httpx.post("http://127.0.0.1:11440/v1/services/research-engine/ensure", timeout=120)
    except httpx.HTTPError:
        pass


def run_case(base: str, case: dict, profile: str | None = None) -> dict:
    _ensure_up(base)
    t = time.monotonic()
    with httpx.Client(timeout=3600) as c:
        if case["mode"] == "quick":
            r = c.post(f"{base}/v1/answer", json={"question": case["q"]})
            r.raise_for_status()
            return _summ(r.json(), time.monotonic() - t, case)
        body = {"question": case["q"], "depth": case["mode"]}
        if profile:
            body["profile"] = profile
        if case.get("max_pages"):
            body["max_pages"] = case["max_pages"]
        job = c.post(f"{base}/v1/research", json=body).json()["job_id"]
        misses = 0
        while True:
            time.sleep(5)
            try:
                r = c.get(f"{base}/v1/jobs/{job}", params={"events": 1})
            except httpx.TransportError:  # a reset poll must not lose a 10-minute job: just poll again
                misses += 1
                if misses >= 6:
                    return {"id": case["id"], "mode": case["mode"], "ok": False, "error": "engine unreachable (job lost)"}
                continue
            if r.status_code == 404:
                return {"id": case["id"], "mode": case["mode"], "ok": False, "error": "job lost (engine restarted)"}
            misses, st = 0, r.json()
            if st["state"] in ("done", "error", "cancelled"):
                break
        if st["state"] != "done":
            return {"id": case["id"], "mode": case["mode"], "wall_s": round(time.monotonic() - t, 1), "ok": False,
                    "error": st.get("error") or st["state"]}
        return _summ(st["result"], time.monotonic() - t, case)


def main(base: str = "http://127.0.0.1:11470", only: list[str] | None = None, profile: str | None = None) -> int:
    rows = []
    for case in CASES:
        if only and case["id"] not in only:
            continue
        print(f"▶ {case['id']} ({case['mode']}) ...", flush=True)
        try:
            try:
                row = run_case(base, case, profile)
            except httpx.TransportError:  # connection reset between cases (Windows); engine may have been woken
                time.sleep(3)
                row = run_case(base, case, profile)
        except Exception as exc:
            row = {"id": case["id"], "mode": case["mode"], "ok": False, "error": f"{type(exc).__name__}: {exc}"}
        rows.append(row)
        print(f"  {'PASS' if row.get('ok') else 'FAIL'} {row.get('wall_s')}s pages={row.get('pages')} "
              f"sources={row.get('sources')} domains={row.get('domains')} cites={row.get('supported')}/{row.get('claims')} "
              f"chars={row.get('answer_chars')} {row.get('error', '')}", flush=True)
    out = paths.workspace() / "evals"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{time.strftime('%Y%m%d-%H%M%S')}-bench.json"
    path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"report: {path}")
    return 0 if all(r.get("ok") for r in rows) else 1
