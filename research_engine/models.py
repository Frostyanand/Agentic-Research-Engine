"""Shared data models (pydantic) used across search, fetch, rank and research."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SearchHit(BaseModel):
    url: str
    title: str = ""
    snippet: str = ""
    provider: str = ""
    rank: int = 0
    published: str | None = None
    score: float = 0.0
    providers: list[str] = Field(default_factory=list)


class SearchResponse(BaseModel):
    query: str
    hits: list[SearchHit] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)
    providers_used: list[str] = Field(default_factory=list)
    cached: bool = False


class FetchResult(BaseModel):
    url: str
    final_url: str = ""
    ok: bool = False
    status: int = 0
    content_type: str = ""
    title: str = ""
    text: str = ""
    published: str | None = None
    via: Literal["cache", "http", "browser", "none"] = "none"
    error: str | None = None
    elapsed_ms: int = 0
    links: list[str] = Field(default_factory=list)


class Chunk(BaseModel):
    id: str
    url: str
    title: str = ""
    text: str
    position: int = 0
    score: float = 0.0
    published: str | None = None
    flags: list[str] = Field(default_factory=list)


class Source(BaseModel):
    n: int
    url: str
    title: str = ""
    quote: str = ""
    published: str | None = None


class ContextPack(BaseModel):
    question: str
    queries: list[str] = Field(default_factory=list)
    chunks: list[Chunk] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    stats: dict[str, Any] = Field(default_factory=dict)
    errors: dict[str, str] = Field(default_factory=dict)


class Answer(BaseModel):
    question: str
    answer: str
    sources: list[Source] = Field(default_factory=list)
    mode: str = "quick"
    stats: dict[str, Any] = Field(default_factory=dict)
    citation_report: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class Event(BaseModel):
    seq: int
    type: str
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    ts: float = 0.0


class JobStatus(BaseModel):
    id: str
    kind: str
    state: Literal["queued", "running", "done", "error", "cancelled"] = "queued"
    params: dict[str, Any] = Field(default_factory=dict)
    progress: float = 0.0
    events: list[Event] = Field(default_factory=list)
    result: Answer | None = None
    error: str | None = None
    created: float = 0.0
    finished: float | None = None
