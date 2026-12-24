"""Jarvis's master model, when it is a remote one. Core keeps the record of who the master is; it is asked at each call.

Page contents go to that model the same way they go to the cloud router. If Core is not there, or the master is the local
model, or the owner keeps research on the cloud router, nothing here is used.
"""
from __future__ import annotations

import time
from pathlib import Path

import httpx

from .jsonfix import strip_thinking

KEEP_S = 2.0
# the plan and the report are waited for and deserve a moment's thought; page notes and checks are many and simple
ROLES = {"planner": ("low", "user"), "writer": ("low", "user")}
SIMPLE = ("off", "background")


class Master:
    def __init__(self, core_url: str, module: str, *, transport=None, now=time.monotonic):
        self.module = module
        self._url = f"{core_url.rstrip('/')}/v1/master"
        self._http = httpx.AsyncClient(timeout=3, transport=transport, trust_env=False)
        self._now, self._at, self._far = now, None, None

    async def remote(self) -> dict | None:
        """The remote model to use now, with its address; None: there is none for this module."""
        if self._at is None or self._now() - self._at >= KEEP_S:
            try:
                r = await self._http.get(self._url, params={"module": self.module})
                found = r.json()
                self._far = found.get("remote") if found.get("who") == "remote" else None
            except (httpx.HTTPError, ValueError, AttributeError):
                self._far = None
            self._at = self._now()
        return self._far

    async def close(self) -> None:
        await self._http.aclose()


class RemoteMasterClient:
    def __init__(self, master: Master, *, effort: str = SIMPLE[0], priority: str = SIMPLE[1], timeout_s: float = 900,
                 transport=None, http=None):
        self.name = "remote-master"
        self.master, self.effort, self.priority = master, effort, priority
        # a request may wait its turn behind the chat and other modules, so it gets long
        self._http = http or httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=5), transport=transport, trust_env=False)

    def for_role(self, role: str) -> "RemoteMasterClient":
        effort, priority = ROLES.get(role, SIMPLE)
        return RemoteMasterClient(self.master, effort=effort, priority=priority, http=self._http)

    async def healthy(self) -> bool:
        return await self.master.remote() is not None

    async def complete(self, messages, *, max_tokens: int = 1024, temperature: float = 0.2, json_mode: bool = False) -> str:
        far = await self.master.remote()
        if not far:
            raise RuntimeError("the remote model is no longer the master")
        key = Path(far["key_file"]).read_text("utf-8").strip() if far.get("key_file") else ""
        body = {"model": far["model"], "max_tokens": max_tokens, "temperature": temperature, "reasoning_effort": self.effort,
                "messages": [{"role": m.role, "content": m.content} for m in messages]}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {key}", "X-Jarvis-Module": self.master.module, "X-Jarvis-Model": far["model"],
                   "X-Jarvis-Priority": self.priority, "X-Jarvis-Once": "1"}
        url = f"{far['url'].rstrip('/')}/chat/completions"
        r = await self._http.post(url, json=body, headers=headers)
        if r.status_code in (400, 422) and json_mode:  # some servers do not take response_format
            body.pop("response_format")
            r = await self._http.post(url, json=body, headers=headers)
        r.raise_for_status()
        choice = r.json()["choices"][0]
        text = strip_thinking(choice["message"].get("content") or "")
        if not text.strip() and choice.get("finish_reason") in ("length", "max_tokens"):
            body["max_tokens"] = min(8000, max(max_tokens * 4, 2500))  # the thinking took all of it
            r = await self._http.post(url, json=body, headers=headers)
            r.raise_for_status()
            text = strip_thinking(r.json()["choices"][0]["message"].get("content") or "")
        return text

    async def close(self) -> None:
        await self._http.aclose()
        await self.master.close()
