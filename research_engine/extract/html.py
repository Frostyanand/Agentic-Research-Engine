"""HTML -> clean markdown text + title + publish date (trafilatura, with a tag-strip fallback)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urldefrag

import trafilatura
from lxml import html as lxml_html
from trafilatura.metadata import extract_metadata

from ..safety import sanitize_text

logging.getLogger("trafilatura").setLevel(logging.ERROR)
logging.getLogger("htmldate").setLevel(logging.ERROR)
_SPA_MARKERS = re.compile(r'id=["\'](root|app|__next|__nuxt)["\']|__NEXT_DATA__|enable javascript|requires javascript|'
                          r'noscript', re.I)


@dataclass
class Extracted:
    title: str = ""
    text: str = ""
    published: str | None = None
    links: list[str] = field(default_factory=list)


def _fallback_text(tree) -> str:
    for bad in tree.xpath("//script|//style|//noscript|//nav|//footer|//header|//aside|//form|//svg"):
        bad.getparent().remove(bad) if bad.getparent() is not None else None
    for xp in ("//main", "//article", "//body"):
        nodes = tree.xpath(xp)
        if nodes:
            text = nodes[0].text_content()
            lines = [ln.strip() for ln in text.splitlines()]
            return "\n".join(ln for ln in lines if ln)
    return ""


def extract_links(tree, base_url: str, limit: int = 300) -> list[str]:
    out, seen = [], set()
    for href in tree.xpath("//a/@href"):
        href = (href or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        url = urldefrag(urljoin(base_url, href))[0]
        if url.startswith(("http://", "https://")) and url not in seen:
            seen.add(url)
            out.append(url)
            if len(out) >= limit:
                break
    return out


def extract_html(html: str, url: str = "") -> Extracted:
    if not html or not html.strip():
        return Extracted()
    text = trafilatura.extract(html, url=url or None, output_format="markdown", include_tables=True,
                               include_links=False, include_comments=False, favor_recall=True, deduplicate=True) or ""
    title, published = "", None
    try:
        meta = extract_metadata(html, default_url=url or None, extensive=False)
        if meta:
            title = meta.title or ""
            published = meta.date or None
    except Exception:
        pass
    links: list[str] = []
    try:
        tree = lxml_html.fromstring(html)
        if not title:
            t = tree.xpath("//title/text()")
            title = t[0].strip() if t else ""
        links = extract_links(tree, url) if url else []
        if len(text) < 200:
            fb = _fallback_text(tree)
            if len(fb) > len(text):
                text = fb
    except Exception:
        pass
    return Extracted(title=sanitize_text(title)[:300], text=sanitize_text(text), published=published, links=links)


def needs_js(html: str, text: str) -> bool:
    if len(text or "") >= 300:
        return False
    h = html or ""
    return "<script" in h.lower() and bool(_SPA_MARKERS.search(h)) or (len(text or "") < 80 and h.lower().count("<script") >= 3)
