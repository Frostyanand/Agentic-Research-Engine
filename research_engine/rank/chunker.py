"""Heading-aware markdown chunking with overlap; each chunk carries its heading path for context."""

from __future__ import annotations

import re

from ..models import Chunk, FetchResult
from ..safety import injection_score
from ..textutil import estimate_tokens, sha1

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])")


def _blocks(text: str):
    """Yield (heading_path, paragraph) pairs."""
    path: list[str] = []
    para: list[str] = []
    for line in text.splitlines():
        m = _HEADING.match(line.strip())
        if m:
            if para:
                yield " > ".join(path), "\n".join(para).strip()
                para = []
            level = len(m.group(1))
            path = path[: level - 1] + [m.group(2).strip()]
            continue
        if not line.strip():
            if para:
                yield " > ".join(path), "\n".join(para).strip()
                para = []
            continue
        para.append(line.rstrip())
    if para:
        yield " > ".join(path), "\n".join(para).strip()


def _split_long(paragraph: str, target: int) -> list[str]:
    if estimate_tokens(paragraph) <= target:
        return [paragraph]
    sentences = _SENT.split(paragraph)
    out, cur = [], ""
    for s in sentences:
        if cur and estimate_tokens(cur + " " + s) > target:
            out.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
        while estimate_tokens(cur) > target * 1.5:  # a single giant "sentence"
            out.append(cur[: target * 4])
            cur = cur[target * 4 :]
    if cur:
        out.append(cur)
    return out


def chunk_document(doc: FetchResult, target_tokens: int = 350, overlap_tokens: int = 50) -> list[Chunk]:
    if not doc.ok or not doc.text.strip():
        return []
    base = sha1(doc.final_url or doc.url)[:8]
    pieces: list[tuple[str, str]] = []
    for heading, para in _blocks(doc.text):
        for part in _split_long(para, target_tokens):
            pieces.append((heading, part))
    chunks: list[Chunk] = []
    cur_head, cur, prev_tail = "", "", ""
    def flush():
        nonlocal cur, prev_tail
        if not cur.strip():
            return
        body = (prev_tail + " " + cur).strip() if prev_tail else cur
        prefix = f"[{cur_head}] " if cur_head else ""
        text = prefix + body
        flags = ["injection"] if injection_score(body) >= 0.5 else []
        chunks.append(Chunk(id=f"{base}-{len(chunks)}", url=doc.final_url or doc.url, title=doc.title, text=text,
                            position=len(chunks), published=doc.published,
                            fetched_at=doc.fetched_at, flags=flags))
        words = cur.split()
        prev_tail = " ".join(words[-overlap_tokens * 3 // 4:]) if overlap_tokens and len(words) > overlap_tokens else ""
        cur = ""
    for heading, part in pieces:
        if cur and (heading != cur_head or estimate_tokens(cur + "\n" + part) > target_tokens):
            flush()
            if heading != cur_head:
                prev_tail = ""
        cur_head = heading
        cur = (cur + "\n" + part).strip()
    flush()
    return chunks
