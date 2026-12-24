"""When a remote model is Jarvis's master, research uses it; Core says whether it is."""
import json

import httpx
import pytest

from research_engine.config import load_settings
from research_engine.llm.client import ChatMessage
from research_engine.llm.master import Master, RemoteMasterClient
from research_engine.llm.router import LLMRouter

pytestmark = pytest.mark.unit


class Stub:
    def __init__(self, name, ok=True, fails=False):
        self.name, self.ok, self.fails, self.calls = name, ok, fails, 0

    async def healthy(self):
        return self.ok

    async def complete(self, messages, **kw):
        self.calls += 1
        if self.fails:
            raise RuntimeError("the link broke")
        return self.name

    async def close(self):
        pass


def router(remote_ok=True, remote_fails=False, **llm):
    return LLMRouter(load_settings({"llm": llm}), {"local": Stub("local"), "cloud": Stub("cloud"),
                                                   "remote": Stub("remote", remote_ok, remote_fails)})


async def test_a_remote_master_takes_every_role_first():
    r = router()
    for role in ("planner", "writer", "worker", "verifier"):
        assert (await r.get(role)).name == "remote", role
    assert await (await r.get("writer")).complete([]) == "remote"


async def test_without_one_the_order_is_as_before():
    r = router(remote_ok=False)
    assert (await r.get("planner")).name == "cloud"


async def test_the_remote_state_is_not_remembered_for_a_minute():
    r = router(remote_ok=False)
    await r.get("planner")
    r.backends["remote"].client.ok = True
    assert (await r.get("planner")).name == "remote"


async def test_a_broken_link_goes_to_the_cloud_router():
    r = router(remote_fails=True)
    assert await (await r.get("writer")).complete([]) == "cloud"


async def test_local_research_and_forced_modes_stay_as_asked():
    r = router(roles={"planner": "local", "worker": "local"})
    assert (await r.get("planner")).name == "local" and (await r.get("worker")).name == "local"
    assert (await r.get("writer")).name == "remote"
    assert (await router(mode="cloud").get("writer")).name == "cloud"
    assert (await router(mode="local").get("writer")).name == "local"


# ---- asking Core and the model
def core(who, tmp_path, seen):
    key = tmp_path / "local.key"
    key.write_text("LOCAL-KEY\n", "utf-8")
    far = {"url": "http://gateway.test/v1", "key_file": str(key), "model": "swift", "lanes": 2}

    def handle(request):
        seen.append(request)
        if request.url.host == "core.test":
            return httpx.Response(200, json={"who": who[0], "remote": far if who[0] == "remote" else None})
        body = json.loads(request.content)
        if body.get("reasoning_effort") == "off" and "fail" in body["messages"][-1]["content"]:
            return httpx.Response(502, json={"error": {"message": "lost"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "<think>x</think>the answer"}, "finish_reason": "stop"}]})
    return httpx.MockTransport(handle)


async def test_core_is_asked_for_this_module_and_the_answer_kept_briefly(tmp_path):
    seen, who, now = [], ["remote"], [100.0]
    m = Master("http://core.test", "research-engine", transport=core(who, tmp_path, seen), now=lambda: now[0])
    assert (await m.remote())["model"] == "swift" and seen[-1].url.params["module"] == "research-engine"
    who[0] = "cloud"
    assert await m.remote() and len(seen) == 1
    now[0] += 2.5
    assert await m.remote() is None


async def test_no_core_means_no_remote_model():
    def refuse(request):
        raise httpx.ConnectError("nobody there")
    assert await Master("http://core.test", "research-engine", transport=httpx.MockTransport(refuse)).remote() is None


async def test_a_request_says_who_asks_and_how_urgent_it_is(tmp_path):
    seen = []
    t = core(["remote"], tmp_path, seen)
    base = RemoteMasterClient(Master("http://core.test", "research-engine", transport=t), transport=t)
    notes, report = base.for_role("worker"), base.for_role("writer")
    assert await notes.complete([ChatMessage("user", "page")], max_tokens=300) == "the answer"
    asked, sent = seen[-1], json.loads(seen[-1].content)
    assert str(asked.url) == "http://gateway.test/v1/chat/completions" and asked.headers["authorization"] == "Bearer LOCAL-KEY"
    assert (asked.headers["x-jarvis-module"], asked.headers["x-jarvis-model"], asked.headers["x-jarvis-once"]) == ("research-engine", "swift", "1")
    assert asked.headers["x-jarvis-priority"] == "background" and sent["reasoning_effort"] == "off" and sent["max_tokens"] == 300
    await report.complete([ChatMessage("user", "write")], json_mode=True)
    asked, sent = seen[-1], json.loads(seen[-1].content)
    assert asked.headers["x-jarvis-priority"] == "user" and sent["reasoning_effort"] == "low"
    assert sent["response_format"] == {"type": "json_object"}
    with pytest.raises(httpx.HTTPStatusError):
        await notes.complete([ChatMessage("user", "fail")])


async def test_the_real_router_has_the_remote_backend():
    r = LLMRouter(load_settings())
    assert isinstance(r.backends["remote"].client, RemoteMasterClient)
    await r.close()
