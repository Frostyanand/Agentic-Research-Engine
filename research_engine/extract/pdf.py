"""PDF bytes -> text (pypdf; first N pages)."""

from __future__ import annotations

import io
import logging

from pypdf import PdfReader

from ..safety import sanitize_text

logging.getLogger("pypdf").setLevel(logging.ERROR)


def extract_pdf(data: bytes, max_pages: int = 40) -> tuple[str, str]:
    reader = PdfReader(io.BytesIO(data))
    title = ""
    try:
        title = (reader.metadata.title or "") if reader.metadata else ""
    except Exception:
        pass
    parts = []
    for page in reader.pages[:max_pages]:
        try:
            parts.append(page.extract_text() or "")
        except Exception:
            continue
    text = sanitize_text("\n\n".join(parts))
    if not title:
        first = next((ln.strip() for ln in text.splitlines() if len(ln.strip()) > 8), "")
        title = first[:200]
    return title, text
