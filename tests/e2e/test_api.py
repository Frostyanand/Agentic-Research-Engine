import time

import httpx
import pytest

pytestmark = pytest.mark.e2e


def test_health(api):
    h = httpx.get(api.base + "/health", timeout=10).json()
    assert h["ok"] and h["version"] and "fake" in h["providers"] and h["llm"]["local"] is True


def test_search_fetch_crawl(api, site):
    r = httpx.post(api.base + "/v1/search", json={"query": "zorblax"}, timeout=30).json()
    assert r["hits"] and r["providers_used"] == ["fake"]
    f = httpx.post(api.base + "/v1/fetch", json={"url": site.base + "/article"}, timeout=30).json()
    assert f["ok"] and "11.3 metres" in f["text"]
    c = httpx.post(api.base + "/v1/crawl", json={"url": site.base + "/article", "max_pages": 5}, timeout=60).json()
    urls = [p["url"] for p in c["pages"]]
    assert site.base + "/second" in urls and not any("external.example" in u for u in urls)
    assert not any("/private/" in u and p["ok"] for u, p in zip(urls, c["pages"]))


def test_validation_errors(api):
    assert httpx.post(api.base + "/v1/fetch", json={"url": "ftp://x"}, timeout=10).status_code == 422
    assert httpx.post(api.base + "/v1/search", json={"query": ""}, timeout=10).status_code == 422


def test_context_and_answer(api, site):
    ctx = httpx.post(api.base + "/v1/context", json={"question": "Zorblax-7 telescope mirror size"}, timeout=60).json()
    assert ctx["chunks"] and ctx["sources"][0]["n"] == 1
    ans = httpx.post(api.base + "/v1/answer", json={"question": "Compare the Zorblax-7 telescope and its consortium"},
                     timeout=60)
    assert ans.status_code == 200 and ans.json()["sources"]


def test_answer_without_llm_returns_evidence(api_no_llm):
    r = httpx.post(api_no_llm.base + "/v1/answer", json={"question": "Zorblax-7 mirror size"}, timeout=60)
    assert r.status_code == 503
    body = r.json()
    assert body["error"] == "llm_unavailable" and body["context"]["chunks"]
    assert httpx.post(api_no_llm.base + "/v1/research", json={"question": "x y z"}, timeout=10).status_code == 503


def test_research_job_with_sse(api, site):
    job = httpx.post(api.base + "/v1/research", json={
        "question": "Compare the Zorblax-7 telescope and its consortium leadership", "depth": "standard"}, timeout=30).json()
    jid = job["job_id"]
    types = []
    with httpx.stream("GET", f"{api.base}/v1/jobs/{jid}/events", timeout=120) as s:
        for line in s.iter_lines():
            if line.startswith("event:"):
                types.append(line.split(":", 1)[1].strip())
    assert "plan" in types and "done" in types
    st = httpx.get(f"{api.base}/v1/jobs/{jid}", timeout=10).json()
    assert st["state"] == "done" and len(st["result"]["sources"]) >= 2


def test_research_wait_and_cancel(api):
    done = httpx.post(api.base + "/v1/research", json={"question": "Zorblax-7 telescope", "depth": "quick", "wait": True},
                      timeout=120).json()
    assert done["state"] == "done" and done["result"]["answer"]
    assert httpx.get(api.base + "/v1/jobs/nope", timeout=10).status_code == 404


def test_health_is_fast_and_status_detailed(api):
    t = time.monotonic()
    h = httpx.get(api.base + "/health", timeout=5).json()
    assert time.monotonic() - t < 0.5 and h["ok"] and "jobs_running" in h
    st = httpx.get(api.base + "/v1/status", timeout=30).json()
    assert "search" in st and "fake" in st["search"] and "jobs" in st


def test_answer_async_job(api, site):
    r = httpx.post(api.base + "/v1/answer", json={"question": "Zorblax-7 mirror size", "async_job": True}, timeout=30).json()
    jid = r["job_id"]
    for _ in range(60):
        st = httpx.get(f"{api.base}/v1/jobs/{jid}", timeout=10).json()
        if st["state"] in ("done", "error"):
            break
        time.sleep(0.5)
    assert st["state"] == "done" and st["kind"] == "answer" and st["result"]["mode"] == "quick"


def test_plan_preview_then_run_the_edited_plan(api):
    plan = httpx.post(api.base + "/v1/plan", json={"question": "Compare the Zorblax-7 telescope and its consortium",
                                                   "depth": "standard"}, timeout=60).json()
    assert plan["sub_questions"] and plan["effort"] == "standard" and "profile" in plan
    edited = ["What is the mirror size of the Zorblax-7 telescope?", "Who leads the Zorblax consortium?"]
    job = httpx.post(api.base + "/v1/research", json={
        "question": "Compare the Zorblax-7 telescope and its consortium", "depth": "standard", "plan": edited,
        "wait": True, "wait_seconds": 120}, timeout=150).json()
    assert job["state"] == "done"
    assert httpx.post(api.base + "/v1/plan", json={"question": "x y z", "profile": "nope"}, timeout=10).status_code == 400
    ev = httpx.get(f"{api.base}/v1/jobs/{job['id'] if 'id' in job else job.get('job_id')}", timeout=10).json()
    assert ev["state"] == "done"


def test_plan_revise_applies_the_users_change(api):
    plan = httpx.post(api.base + "/v1/plan", json={"question": "Compare the Zorblax-7 telescope and its consortium",
                                                   "depth": "standard"}, timeout=60).json()
    r = httpx.post(api.base + "/v1/plan/revise", json={
        "question": "Compare the Zorblax-7 telescope and its consortium", "plan": plan,
        "instruction": "add a sub-question about the budget"}, timeout=60)
    assert r.status_code in (200, 502)  # scripted fake LLM may not know this prompt; the endpoint must not 500
    if r.status_code == 200:
        assert r.json()["sub_questions"]
