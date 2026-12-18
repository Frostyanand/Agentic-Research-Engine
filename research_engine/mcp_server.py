"""MCP stdio server. Tools proxy to the HTTP service (auto-woken via Jarvis Core, or spawned locally)."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import httpx
from mcp.server.fastmcp import FastMCP

from .config import load_settings
from .format import fmt_answer, fmt_context, fmt_fetch, fmt_search
from .paths import MODULE_DIR

settings = load_settings()
BASE = os.environ.get("RESEARCH_URL", f"http://127.0.0.1:{settings.service.port}")
CORE = settings.llm.core_url
mcp = FastMCP("research-engine", instructions=(
    "Live web research for Jarvis agents. Use web_answer for most factual/current questions (fast, cited). "
    "Use web_context to get ranked evidence and write the answer yourself. Use deep_research for comparisons, "
    "reports and multi-part questions. Use web_search/web_fetch/web_crawl for manual browsing. Cite sources as [n]."))


def _healthy() -> bool:
    try:
        return httpx.get(f"{BASE}/health", timeout=45).json().get("ok", False)
    except Exception:
        return False


def ensure_service() -> None:
    if _healthy():
        return
    try:  # Jarvis Core supervisor wakes on-demand modules
        httpx.post(f"{CORE}/v1/services/research-engine/ensure", json={}, timeout=70)
        if _healthy():
            return
    except Exception:
        pass
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    logs = MODULE_DIR / "logs"
    logs.mkdir(exist_ok=True)
    with open(logs / "research-engine.log", "ab") as out:
        subprocess.Popen([sys.executable, "-m", "research_engine.cli", "serve"], cwd=str(MODULE_DIR), stdout=out,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
    for _ in range(90):
        time.sleep(0.5)
        if _healthy():
            return
    raise RuntimeError("research-engine service did not start; run START.bat and check logs/")


def _post(path: str, body: dict, timeout: float = 300) -> httpx.Response:
    ensure_service()
    return httpx.post(f"{BASE}{path}", json=body, timeout=timeout)


@mcp.tool()
def web_search(query: str, max_results: int = 10, focus: str = "web", time_range: str | None = None) -> str:
    """Search the live web (multiple engines merged). focus: web|news|academic|code|discussion|wiki.
    time_range: day|week|month|year. Returns ranked results with URLs and snippets."""
    r = _post("/v1/search", {"query": query, "max_results": max_results, "focus": focus, "time_range": time_range}, 60)
    return fmt_search(r.json()) if r.status_code == 200 else f"search failed: {r.text[:300]}"


@mcp.tool()
def web_fetch(url: str, render: str = "auto", max_chars: int = 30000) -> str:
    """Read one web page or PDF as clean markdown. render: auto (browser only when needed) | never | always."""
    r = _post("/v1/fetch", {"url": url, "render": render, "max_chars": max_chars}, 90)
    return fmt_fetch(r.json()) if r.status_code == 200 else f"fetch failed: {r.text[:300]}"


@mcp.tool()
def web_crawl(url: str, max_pages: int = 10, max_depth: int = 2, query: str | None = None,
              include: list[str] | None = None, max_chars_per_page: int = 6000) -> str:
    """Crawl a site (same domain) breadth/best-first and return the text of each page. Good for docs sites."""
    r = _post("/v1/crawl", {"url": url, "max_pages": max_pages, "max_depth": max_depth, "query": query,
                            "include": include, "max_chars": max_chars_per_page}, 300)
    if r.status_code != 200:
        return f"crawl failed: {r.text[:300]}"
    return "\n\n---\n\n".join(fmt_fetch(p) for p in r.json()["pages"])


@mcp.tool()
def web_context(question: str, max_sources: int = 8, max_chunks: int = 12, focus: str = "web",
                time_range: str | None = None) -> str:
    """Search + read + rank, WITHOUT writing an answer: returns the most relevant evidence passages with numbered
    sources so you can reason and cite [n] yourself. Fast; no LLM needed."""
    r = _post("/v1/context", {"question": question, "max_sources": max_sources, "max_chunks": max_chunks,
                              "focus": focus, "time_range": time_range}, 180)
    return fmt_context(r.json()) if r.status_code == 200 else f"context failed: {r.text[:300]}"


@mcp.tool()
def web_answer(question: str, focus: str = "web", time_range: str | None = None) -> str:
    """Answer a question from live web sources with verified [n] citations (one search round, ~10-40 s)."""
    r = _post("/v1/answer", {"question": question, "focus": focus, "time_range": time_range}, 300)
    if r.status_code == 503:
        data = r.json()
        return "No LLM available to write an answer; here is the evidence instead:\n\n" + fmt_context(data["context"])
    return fmt_answer(r.json()) if r.status_code == 200 else f"answer failed: {r.text[:300]}"


@mcp.tool()
def deep_research(question: str, depth: str = "auto", focus: str = "web", max_pages: int | None = None,
                  wait_seconds: int = 600) -> str:
    """Multi-step deep research (plan -> parallel sub-questions -> reflect -> cited report). depth: auto|standard|deep.
    Waits up to wait_seconds; if still running, returns a job id for research_status."""
    r = _post("/v1/research", {"question": question, "depth": depth, "focus": focus, "max_pages": max_pages,
                               "wait": True, "wait_seconds": wait_seconds}, wait_seconds + 30)
    if r.status_code != 200:
        return f"research failed: {r.text[:300]}"
    job = r.json()
    if job.get("state") == "done" and job.get("result"):
        return fmt_answer(job["result"])
    return f"Research still {job.get('state')} (job_id={job.get('id')}, progress={job.get('progress')}). " \
           f"Call research_status with this job_id.{' Error: ' + job['error'] if job.get('error') else ''}"


@mcp.tool()
def research_status(job_id: str) -> str:
    """Check a deep_research job; returns the report when done."""
    ensure_service()
    r = httpx.get(f"{BASE}/v1/jobs/{job_id}", params={"events": 8}, timeout=30)
    if r.status_code != 200:
        return f"unknown job {job_id}"
    job = r.json()
    if job["state"] == "done" and job.get("result"):
        return fmt_answer(job["result"])
    recent = "\n".join(f"- {e['type']}: {e['message']}" for e in job.get("events", []))
    return f"state={job['state']} progress={job['progress']:.0%}\n{recent}" + (f"\nerror: {job['error']}" if job.get("error") else "")


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
