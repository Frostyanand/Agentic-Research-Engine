"""The research engine must share the master's Ollama worker (6 GB VRAM cannot hold two 9B copies).

Simulates the master app's lease (same tag / num_ctx / models_dir it would send, priority 70), runs a research
answer, and asserts via Core GET /v1/leases that every Ollama lease points at ONE worker process."""

import httpx
import pytest

from research_engine.deps import Deps
from research_engine.llm.router import LLMRouter
from research_engine.research.quick import quick_answer

pytestmark = pytest.mark.live


async def test_single_ollama_worker_during_research():
    deps = Deps.create()
    s = deps.settings.llm
    core = s.core_url
    try:
        httpx.get(f"{core}/health", timeout=3).raise_for_status()
    except Exception:
        pytest.skip("Jarvis Core not running")
    master_body = {"module": "master-sim", "engine": "ollama", "model": s.local_model, "num_ctx": s.local_num_ctx,
                   "priority": 70, "ttl_sec": 900, "runtime_preference": "auto", "domain": s.local_domain}
    if s.get("local_models_dir"):
        master_body["models_dir"] = s.local_models_dir
    master = httpx.post(f"{core}/v1/runtime/acquire", json=master_body, timeout=240).json()
    assert master.get("endpoint_url"), master
    deps.llm = LLMRouter(deps.settings.__class__({**deps.settings.as_dict(), "llm": {**s.as_dict(), "mode": "local"}}))
    try:
        ans = await quick_answer("Who created the Python programming language?", deps=deps)
        assert ans.answer
        local = deps.llm.backends["local"].client
        assert local.reused is True, "research-engine got a new Ollama worker instead of the master's"
        leases = httpx.get(f"{core}/v1/leases", timeout=10).json()["leases"]
        ollama = [lz for lz in leases if lz.get("engine") == "ollama"]
        pids = {lz.get("worker_pid") for lz in ollama}
        ports = {lz.get("port") for lz in ollama}
        assert len(pids) == 1 and len(ports) == 1, f"more than one Ollama worker: {ollama}"
        assert {lz.get("module") for lz in ollama} >= {"master-sim", "research-engine"}
    finally:
        await deps.close()
        httpx.post(f"{core}/v1/runtime/release", json={"lease_id": master["lease_id"]}, timeout=30)
