import httpx
import pytest
import respx

from research_engine.config import load_settings
from research_engine.llm.client import ChatMessage
from research_engine.llm.ollama_core import CoreOllamaClient
from research_engine.llm.openai_compat import OpenAICompatClient
from research_engine.llm.router import LLMRouter, LLMUnavailable

pytestmark = pytest.mark.unit


class Stub:
    def __init__(self, name, ok):
        self.name, self.ok, self.closed = name, ok, False

    async def healthy(self):
        return self.ok

    async def complete(self, messages, **kw):
        return self.name

    async def close(self):
        self.closed = True


async def test_role_preferences_auto():
    r = LLMRouter(load_settings(), {"local": Stub("local", True), "cloud": Stub("cloud", True)})
    assert (await r.get("planner")).name == "cloud"
    assert (await r.get("worker")).name == "cloud"  # keep the shared local model free for the master
    r2 = LLMRouter(load_settings({"llm": {"roles": {"worker": "local"}}}),
                   {"local": Stub("local", True), "cloud": Stub("cloud", True)})
    assert (await r2.get("worker")).name == "local"


async def test_fallback_when_preferred_down():
    r = LLMRouter(load_settings(), {"local": Stub("local", True), "cloud": Stub("cloud", False)})
    assert (await r.get("writer")).name == "local"


async def test_unavailable_when_all_down():
    r = LLMRouter(load_settings(), {"local": Stub("local", False), "cloud": Stub("cloud", False)})
    with pytest.raises(LLMUnavailable):
        await r.get("writer")


async def test_forced_mode():
    r = LLMRouter(load_settings({"llm": {"mode": "local"}}), {"local": Stub("local", True), "cloud": Stub("cloud", True)})
    assert (await r.get("planner")).name == "local"


@respx.mock
async def test_core_ollama_lease_and_chat():
    respx.post("http://core.test/v1/runtime/acquire").mock(
        return_value=httpx.Response(200, json={"lease_id": "L1", "endpoint_url": "http://ollama.test"}))
    chat = respx.post("http://ollama.test/api/chat").mock(
        return_value=httpx.Response(200, json={"message": {"content": "<think>x</think>hello"}}))
    release = respx.post("http://core.test/v1/runtime/release").mock(return_value=httpx.Response(200, json={"ok": True}))
    c = CoreOllamaClient(core_url="http://core.test", model="m:1")
    out = await c.complete([ChatMessage("user", "hi")], json_mode=True)
    assert out == "hello"
    sent = chat.calls.last.request
    assert b'"format":"json"' in sent.content.replace(b" ", b"") and b'"think":false' in sent.content.replace(b" ", b"")
    await c.close()
    assert release.called


@respx.mock
async def test_openai_compat_retries_without_response_format():
    route = respx.post("http://router.test/v1/chat/completions").mock(side_effect=[
        httpx.Response(400, json={"error": "response_format unsupported"}),
        httpx.Response(200, json={"choices": [{"message": {"content": '{"a":1}'}}]}),
    ])
    c = OpenAICompatClient(base_url="http://router.test")
    assert await c.complete([ChatMessage("user", "x")], json_mode=True) == '{"a":1}'
    assert route.call_count == 2
    await c.close()


@respx.mock
async def test_core_acquire_matches_master_lease_params():
    import json

    acq = respx.post("http://core.test/v1/runtime/acquire").mock(
        return_value=httpx.Response(200, json={"lease_id": "L2", "reused": True, "endpoint_url": "http://o.test"}))
    respx.post("http://o.test/api/chat").mock(return_value=httpx.Response(200, json={"message": {"content": "ok"}}))
    c = CoreOllamaClient(core_url="http://core.test", model="ornith-uncensored:9b", num_ctx=8192,
                         models_dir="C:/J/modules/Portable_Agentic-dev-kit/models")
    await c.complete([ChatMessage("user", "hi")])
    body = json.loads(acq.calls.last.request.content)
    assert body["runtime_preference"] == "auto" and body["num_ctx"] == 8192 and body["priority"] == 30
    assert body["models_dir"].endswith("models") and "kv_cache_type" not in body
    assert c.reused is True
    c.lease_id = None
    await c.close()


class Boom(Stub):
    async def complete(self, messages, **kw):
        raise RuntimeError("upstream exhausted")


async def test_failover_to_local_when_cloud_call_fails():
    cloud, local = Boom("cloud", True), Stub("local", True)
    r = LLMRouter(load_settings(), {"local": local, "cloud": cloud})
    llm = await r.get("writer")
    assert await llm.complete([ChatMessage("user", "x")]) == "local"
    assert llm.name == "local"
    assert (await r.get("writer")).names == ["local"]  # cloud is backed off now


@respx.mock
async def test_per_role_cloud_models():
    import json

    route = respx.post("http://router.test/v1/chat/completions").mock(
        side_effect=lambda req: httpx.Response(200, json={"choices": [{"message": {"content": json.loads(req.content)["model"]}}]}))
    respx.get("http://router.test/health").mock(return_value=httpx.Response(200, json={"ok": True}))
    s = load_settings({"llm": {"mode": "cloud", "cloud_url": "http://router.test",
                               "cloud_models": {"writer": "big-model", "worker": "fast-model"}}})
    r = LLMRouter(s)
    assert await (await r.get("writer")).complete([ChatMessage("user", "x")]) == "big-model"
    assert await (await r.get("worker")).complete([ChatMessage("user", "x")]) == "fast-model"
    assert await (await r.get("planner")).complete([ChatMessage("user", "x")]) == "auto"
    assert route.call_count == 3
    await r.close()


@respx.mock
async def test_cloud_client_retries_when_reasoning_ate_the_token_budget():
    seen = []

    def reply(request):
        import json as _j

        seen.append(_j.loads(request.content)["max_tokens"])
        if len(seen) == 1:
            return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{\"ok\": true}"}, "finish_reason": "stop"}]})

    respx.post("http://cloud.test/v1/chat/completions").mock(side_effect=reply)
    c = OpenAICompatClient(base_url="http://cloud.test", model="m")
    out = await c.complete([ChatMessage("user", "x")], max_tokens=500)
    assert out == '{"ok": true}' and seen == [500, 2500]
    await c.close()
