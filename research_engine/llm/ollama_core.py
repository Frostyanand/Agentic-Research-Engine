"""Local LLM through Jarvis Core: lease an Ollama worker (VRAM-aware, low priority) and chat with it."""

from __future__ import annotations

import asyncio
import logging

import httpx

from .jsonfix import strip_thinking

log = logging.getLogger(__name__)


class CoreOllamaClient:
    def __init__(self, *, core_url: str, model: str, domain: str = "agentic-coding", num_ctx: int = 8192,
                 priority: int = 30, timeout_s: float = 240, ttl_sec: int = 600, models_dir: str = ""):
        self.name = f"local:{model}"
        self.core_url = core_url.rstrip("/")
        self.model = model
        self.domain = domain
        self.num_ctx = num_ctx
        self.priority = priority
        self.timeout_s = timeout_s
        self.ttl_sec = ttl_sec
        self.models_dir = models_dir
        self.reused: bool | None = None
        self.lease_id: str | None = None
        self.endpoint: str | None = None
        self._lock = asyncio.Lock()
        self._hb: asyncio.Task | None = None
        self._http = httpx.AsyncClient(timeout=timeout_s)

    async def healthy(self) -> bool:
        try:
            r = await self._http.get(f"{self.core_url}/health", timeout=3)
            if r.status_code != 200 or not r.json().get("ok"):
                return False
            models = await self._http.get(f"{self.core_url}/v1/models", timeout=5)
            ids = [m.get("tag") or m.get("id", "") for m in models.json().get("models", [])]
            return any(self.model == i or i.endswith("/" + self.model) for i in ids) or any(
                self.model in (m.get("id") or "") for m in models.json().get("models", []))
        except Exception:
            return False

    async def _acquire(self) -> None:
        # Same model + num_ctx + models_dir (+ default kv cache, runtime "auto") as the master's lease, so Core's
        # warm-worker fast path reuses the master's Ollama instance instead of spawning a second copy.
        body = {"module": "research-engine", "engine": "ollama", "model": self.model, "domain": self.domain,
                "num_ctx": self.num_ctx, "priority": self.priority, "ttl_sec": self.ttl_sec,
                "runtime_preference": "auto", "wait_timeout_sec": 60}
        if self.models_dir:
            body["models_dir"] = self.models_dir
        r = await self._http.post(f"{self.core_url}/v1/runtime/acquire", json=body, timeout=180)
        data = r.json()
        if r.status_code >= 400 or not data.get("endpoint_url"):
            raise RuntimeError(f"core acquire failed ({r.status_code}): {str(data)[:300]}")
        self.lease_id = data.get("lease_id")
        self.reused = bool(data.get("reused"))
        self.endpoint = data["endpoint_url"].rstrip("/")
        if self._hb is None or self._hb.done():
            self._hb = asyncio.create_task(self._heartbeat())
        log.info("leased %s at %s (%s, reused=%s)", self.model, self.endpoint, self.lease_id, self.reused)

    async def _heartbeat(self) -> None:
        while self.lease_id:
            await asyncio.sleep(60)
            try:
                await self._http.post(f"{self.core_url}/v1/runtime/heartbeat", json={"lease_id": self.lease_id}, timeout=5)
            except Exception:
                pass

    async def _chat(self, payload: dict) -> str:
        async with self._lock:
            if not self.endpoint:
                await self._acquire()
        r = await self._http.post(f"{self.endpoint}/api/chat", json=payload)
        r.raise_for_status()
        return (r.json().get("message") or {}).get("content", "")

    async def complete(self, messages, *, max_tokens=1024, temperature=0.2, json_mode=False) -> str:
        payload = {"model": self.model, "stream": False, "think": False,
                   "messages": [{"role": m.role, "content": m.content} for m in messages],
                   "options": {"num_ctx": self.num_ctx, "temperature": temperature, "num_predict": max_tokens},
                   "keep_alive": "10m"}
        if json_mode:
            payload["format"] = "json"
        try:
            text = await self._chat(payload)
        except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.HTTPStatusError) as exc:
            log.info("local llm error (%s); re-acquiring lease", exc)
            self.endpoint = None
            text = await self._chat(payload)
        return strip_thinking(text)

    async def close(self) -> None:
        if self._hb:
            self._hb.cancel()
        if self.lease_id:
            try:
                await self._http.post(f"{self.core_url}/v1/runtime/release", json={"lease_id": self.lease_id}, timeout=10)
            except Exception:
                pass
            self.lease_id = None
        await self._http.aclose()
