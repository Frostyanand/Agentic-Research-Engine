"""FastAPI service: search / fetch / crawl / context / answer / research jobs (SSE) on 127.0.0.1:11470."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from . import __version__
from .crawl import crawl
from .deps import Deps
from .core_activity import CoreActivityLease
from .jobs import JobManager
from .llm.router import LLMUnavailable
from .research.orchestrator import deep_research, make_plan, revise_plan
from .research.quick import build_context, quick_answer
from .local_only import LocalOnly

log = logging.getLogger("research_engine")
Focus = Literal["web", "news", "academic", "code", "discussion", "wiki"]
TimeRange = Literal["day", "week", "month", "year"] | None


class SearchReq(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    max_results: int = Field(10, ge=1, le=50)
    focus: Focus = "web"
    time_range: TimeRange = None
    providers: list[str] | None = None


class FetchReq(BaseModel):
    url: str = Field(pattern=r"^https?://")
    render: Literal["auto", "never", "always"] = "auto"
    max_chars: int = Field(60000, ge=500, le=500000)


class CrawlReq(BaseModel):
    url: str = Field(pattern=r"^https?://")
    max_pages: int = Field(20, ge=1, le=200)
    max_depth: int = Field(2, ge=0, le=5)
    same_domain: bool = True
    include: list[str] | None = None
    query: str | None = None
    max_chars: int = Field(20000, ge=500, le=200000)


class ContextReq(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    focus: Focus = "web"
    time_range: TimeRange = None
    max_sources: int = Field(8, ge=1, le=30)
    max_chunks: int = Field(12, ge=1, le=60)


class AnswerReq(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    messages: list[dict] | None = None
    focus: Focus = "web"
    time_range: TimeRange = None
    max_sources: int = Field(8, ge=1, le=20)
    async_job: bool = Field(False, description="Return {job_id} at once and run as a background job (poll /v1/jobs/{id})."
                                               " Use behind proxies with request timeouts.")


class ResearchReq(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    depth: Literal["auto", "quick", "standard", "deep"] = "auto"
    focus: Focus = "web"
    time_range: TimeRange = None
    max_pages: int | None = Field(None, ge=1, le=300)
    max_seconds: float | None = Field(None, ge=10, le=3600)
    wait: bool = False
    wait_seconds: float = Field(600, ge=1, le=3600)
    profile: str | None = None            # protocol profile: cloud | hybrid | local (default from config)
    plan: list | dict | None = None       # an approved/edited plan from /v1/plan: run exactly this
    reverify: bool | None = None          # re-check claims that failed verification (default from config)


class PlanReviseReq(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    plan: dict | list
    instruction: str = Field(min_length=2, max_length=2000)
    profile: str | None = None


class PlanReq(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    depth: Literal["auto", "quick", "standard", "deep"] = "deep"
    focus: Focus = "web"
    max_pages: int | None = Field(None, ge=1, le=300)
    profile: str | None = None


async def _refresh_llm_status(d: Deps, state: dict) -> None:
    while True:
        try:
            state["llm_status"] = await asyncio.wait_for(d.llm.status(), 60)
        except Exception:
            pass
        await asyncio.sleep(60)


def _warm_models(d: Deps) -> None:
    """Load the CPU ranking models and run one tiny pass so the first real question does not pay for it."""
    try:
        if d.embedder is not None and d.embedder.available:
            d.embedder.embed(["warm up"])
            d.embedder.embed_query("warm up")
        if d.reranker is not None and d.reranker.available:
            d.reranker.score("warm up", ["warm up"])
    except Exception:
        pass


def create_app(deps: Deps | None = None) -> FastAPI:
    state: dict = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        d = deps or Deps.create()
        state["deps"] = d
        activity = CoreActivityLease(d.settings.llm.core_url, enabled=deps is None)
        state["activity"] = activity
        state["jobs"] = JobManager(d.cache, d.settings.service.max_concurrent_jobs, activity=activity)
        state["llm_status"] = {}
        refresher = asyncio.create_task(_refresh_llm_status(d, state))
        warmer = asyncio.create_task(asyncio.to_thread(_warm_models, d)) if deps is None else None
        yield
        refresher.cancel()
        if warmer is not None:
            warmer.cancel()
        await state["jobs"].shutdown()
        await activity.close()
        if deps is None:
            await d.close()

    app = FastAPI(title="Jarvis Research Engine", version=__version__, lifespan=lifespan)

    class HoldCoreLease:
        """Pure-ASGI middleware (safe with SSE streaming). Clients that talk to the port directly, not via Core's
        proxy, are invisible to Core's reaper; hold the activity lease for any in-flight real request so the engine
        isn't evicted mid-request."""

        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            act = state.get("activity")
            if scope["type"] != "http" or not act or scope.get("path") in ("/health", "/v1/status"):
                return await self.inner(scope, receive, send)
            await act.job_started()
            try:
                await self.inner(scope, receive, send)
            finally:
                await asyncio.shield(act.job_finished())

    app.add_middleware(HoldCoreLease)
    app.add_middleware(LocalOnly)  # outermost: refused requests reach nothing

    def D() -> Deps:
        return state["deps"]

    @app.get("/health")
    async def health():
        """Fast liveness for Jarvis Core (its checks time out after ~0.5-1 s): no network probes here.
        LLM status is the last value from a background refresher; full detail is at /v1/status."""
        d = D()
        jobs: JobManager = state["jobs"]
        return {"ok": True, "version": __version__, "llm": state.get("llm_status", {}),
                "providers": [n for n, ok in d.search.status().items() if ok],
                "browser": d.fetcher.browser.state,
                "jobs_running": sum(1 for j in jobs.jobs.values() if j.state == "running")}

    @app.get("/v1/status")
    async def status():
        d = D()
        try:
            llm = await asyncio.wait_for(d.llm.status(), 60)
            state["llm_status"] = llm
        except Exception:
            llm = state.get("llm_status", {})
        return {"ok": True, "version": __version__, "llm": llm,
                "llm_models": {"local": d.settings.llm.local_model, "cloud_url": d.settings.llm.cloud_url,
                               "cloud_models": d.settings.llm.get("cloud_models").as_dict()
                               if d.settings.llm.get("cloud_models") else {}},
                "search": d.search.health(), "browser": d.fetcher.browser.state, "cache": d.cache.stats(),
                "ranking": {"embedder": bool(d.embedder and d.embedder.enabled),
                            "reranker": bool(d.reranker and d.reranker.enabled)},
                "core_activity_lease": state["activity"].lease_id,
                "jobs": {s: sum(1 for j in state["jobs"].jobs.values() if j.state == s)
                         for s in ("queued", "running", "done", "error", "cancelled")}}

    @app.post("/v1/search")
    async def search(req: SearchReq):
        return await D().search.search(req.query, max_results=req.max_results, focus=req.focus,
                                       time_range=req.time_range, providers=req.providers)

    @app.post("/v1/fetch")
    async def fetch(req: FetchReq):
        return await D().fetcher.fetch(req.url, render=req.render, max_chars=req.max_chars)

    @app.post("/v1/crawl")
    async def do_crawl(req: CrawlReq):
        pages = await crawl(D().fetcher, req.url, max_pages=req.max_pages, max_depth=req.max_depth,
                            same_domain=req.same_domain, include=req.include, query=req.query)
        for p in pages:
            p.text = p.text[: req.max_chars]
            p.links = []
        return {"start_url": req.url, "pages": pages, "ok": sum(p.ok for p in pages)}

    @app.post("/v1/context")
    async def context(req: ContextReq):
        return await build_context(req.question, deps=D(), focus=req.focus, time_range=req.time_range,
                                   max_sources=req.max_sources, max_chunks=req.max_chunks)

    @app.post("/v1/answer")
    async def answer(req: AnswerReq):
        if req.async_job:
            try:
                await D().llm.get("writer")
            except LLMUnavailable as exc:
                pack = await build_context(req.question, deps=D(), focus=req.focus, time_range=req.time_range)
                return JSONResponse(status_code=503, content={"error": "llm_unavailable", "detail": str(exc),
                                                              "context": json.loads(pack.model_dump_json())})

            def factory(emit, cancel):
                emit("search", "quick answer")
                return quick_answer(req.question, deps=D(), messages=req.messages, focus=req.focus,
                                    time_range=req.time_range, max_sources=req.max_sources, emit=emit)

            job_id = state["jobs"].start("answer", req.model_dump(), factory, priority=True)
            return {"job_id": job_id, "state": state["jobs"].get(job_id).state}
        try:
            return await quick_answer(req.question, deps=D(), messages=req.messages, focus=req.focus,
                                      time_range=req.time_range, max_sources=req.max_sources)
        except LLMUnavailable as exc:
            pack = await build_context(req.question, deps=D(), focus=req.focus, time_range=req.time_range)
            return JSONResponse(status_code=503, content={"error": "llm_unavailable", "detail": str(exc),
                                                          "context": json.loads(pack.model_dump_json())})

    @app.post("/v1/plan")
    async def plan_endpoint(req: PlanReq):
        """Scope a research run without running it, so the user (via the master) can approve or edit the plan."""
        try:
            return await make_plan(req.question, deps=D(), depth=req.depth, focus=req.focus, max_pages=req.max_pages,
                                   profile=req.profile)
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from exc

    @app.post("/v1/plan/revise")
    async def plan_revise(req: PlanReviseReq):
        """Apply the user's change request ("drop privacy, add rate limits") to a drafted plan."""
        try:
            return await revise_plan(req.question, req.plan, req.instruction, deps=D(), profile=req.profile)
        except (LLMUnavailable, ValueError) as exc:
            raise HTTPException(502, detail=str(exc)) from exc

    @app.post("/v1/research")
    async def research(req: ResearchReq):
        jobs: JobManager = state["jobs"]
        try:
            await D().llm.get("writer")
        except LLMUnavailable as exc:
            raise HTTPException(503, detail={"error": "llm_unavailable", "detail": str(exc)}) from exc
        params = req.model_dump()

        def factory(emit, cancel):
            return deep_research(req.question, deps=D(), depth=req.depth, focus=req.focus, max_pages=req.max_pages,
                                 max_seconds=req.max_seconds, time_range=req.time_range, emit=emit, cancel=cancel,
                                 profile=req.profile, plan_override=req.plan, reverify=req.reverify)

        job_id = jobs.start("research", params, factory)
        if req.wait:
            job = await jobs.wait(job_id, req.wait_seconds)
            return job
        return {"job_id": job_id, "state": jobs.get(job_id).state}

    @app.get("/v1/jobs/{job_id}")
    async def job(job_id: str, events: int = 50):
        j = state["jobs"].get(job_id)
        if not j:
            raise HTTPException(404, "unknown job")
        out = j.model_copy()
        out.events = j.events[-events:] if events else []
        return out

    @app.get("/v1/jobs/{job_id}/events")
    async def job_events(job_id: str, after: int = -1):
        jobs: JobManager = state["jobs"]
        if job_id not in jobs.jobs:
            raise HTTPException(404, "unknown job")

        async def gen():
            async for ev in jobs.events(job_id, after):
                yield {"event": ev.type, "id": str(ev.seq), "data": ev.model_dump_json()}

        return EventSourceResponse(gen())

    @app.post("/v1/jobs/{job_id}/cancel")
    async def cancel(job_id: str):
        return {"cancelled": state["jobs"].cancel(job_id)}

    @app.post("/v1/admin/shutdown")
    async def shutdown():
        server = getattr(app.state, "server", None)
        if server is not None:
            asyncio.get_running_loop().call_later(0.3, lambda: setattr(server, "should_exit", True))
        else:
            asyncio.get_running_loop().call_later(0.3, lambda: os.kill(os.getpid(), signal.SIGTERM))
        return {"ok": True}

    return app
