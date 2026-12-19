"""OpenAI-compatible chat backend (Jarvis cloud-router by default, or any /v1/chat/completions server)."""

from __future__ import annotations

import httpx

from .jsonfix import strip_thinking


class OpenAICompatClient:
    def __init__(self, *, base_url: str, model: str = "auto", api_key: str = "", timeout_s: float = 240):
        self.name = f"cloud:{model}"
        self.base_url = base_url.rstrip("/")
        self.model = model
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.AsyncClient(timeout=timeout_s, headers=headers)

    async def healthy(self) -> bool:
        """Cheap liveness: the router's /health when it has one (Jarvis cloud-router does), else a tiny chat call.
        A router that is up but has no working upstream is caught by the failover wrapper on the first real call."""
        try:
            r = await self._http.get(f"{self.base_url}/health", timeout=5)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("application/json"):
                return bool(r.json().get("ok", True))
        except Exception:
            pass
        try:
            r = await self._http.post(f"{self.base_url}/v1/chat/completions", timeout=90, json={
                "model": self.model, "max_tokens": 5, "messages": [{"role": "user", "content": "Reply OK"}]})
            return r.status_code == 200 and bool((r.json().get("choices") or [{}])[0].get("message"))
        except Exception:
            return False

    async def _once(self, messages, max_tokens, temperature, json_mode) -> tuple[str, str]:
        body = {"model": self.model, "max_tokens": max_tokens, "temperature": temperature,
                "messages": [{"role": m.role, "content": m.content} for m in messages]}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        r = await self._http.post(f"{self.base_url}/v1/chat/completions", json=body)
        if r.status_code in (400, 422) and json_mode:  # some upstreams reject response_format
            body.pop("response_format", None)
            r = await self._http.post(f"{self.base_url}/v1/chat/completions", json=body)
        r.raise_for_status()
        data = r.json()
        if "error" in data and not data.get("choices"):
            raise RuntimeError(str(data["error"])[:300])
        choice = data["choices"][0]
        return strip_thinking(choice["message"].get("content") or ""), str(choice.get("finish_reason") or "")

    async def complete(self, messages, *, max_tokens=1024, temperature=0.2, json_mode=False) -> str:
        text, finish = await self._once(messages, max_tokens, temperature, json_mode)
        if not text.strip() and finish in ("length", "max_tokens", ""):
            # A reasoning model spent the whole budget thinking and returned nothing: retry once with room to answer.
            text, _ = await self._once(messages, min(8000, max(max_tokens * 4, 2500)), temperature, json_mode)
        return text

    async def close(self) -> None:
        await self._http.aclose()
