"""Fast fetch path: curl_cffi with Chrome TLS/HTTP2 impersonation, byte cap, total deadline, charset detection."""

from __future__ import annotations

import asyncio
import re
import warnings
from dataclasses import dataclass

from charset_normalizer import from_bytes
from curl_cffi.requests import AsyncSession

warnings.filterwarnings("ignore", message=".*Proactor event loop.*")
_META_CHARSET = re.compile(rb'<meta[^>]+charset=["\']?([A-Za-z0-9_\-]+)', re.I)
_HEADER_CHARSET = re.compile(r"charset=([A-Za-z0-9_\-]+)", re.I)


@dataclass
class RawResponse:
    url: str
    final_url: str
    status: int
    content_type: str
    body: bytes
    truncated: bool = False

    @property
    def is_pdf(self) -> bool:
        return "pdf" in self.content_type.lower() or self.body[:5] == b"%PDF-"

    @property
    def is_html(self) -> bool:
        ct = self.content_type.lower()
        return "html" in ct or "xml" in ct or (not ct and b"<html" in self.body[:2000].lower())

    @property
    def is_text(self) -> bool:
        ct = self.content_type.lower()
        return ct.startswith("text/") or "json" in ct

    def text(self) -> str:
        """Decode strictly with header charset, then <meta> charset, then UTF-8; else detect. Lying headers are common."""
        candidates = []
        m = _HEADER_CHARSET.search(self.content_type or "")
        if m:
            candidates.append(m.group(1))
        mm = _META_CHARSET.search(self.body[:4096])
        if mm:
            candidates.append(mm.group(1).decode("ascii", "ignore"))
        candidates.append("utf-8")
        for enc in dict.fromkeys(c.lower() for c in candidates):
            try:
                return self.body.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        best = from_bytes(self.body).best()
        return str(best) if best else self.body.decode("utf-8", errors="replace")


class FetchError(Exception):
    pass


class HttpFetcher:
    def __init__(self, *, timeout_s: float = 15, max_bytes: int = 5_000_000, max_redirects: int = 5):
        self.timeout_s = timeout_s
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self._session: AsyncSession | None = None

    def _sess(self) -> AsyncSession:
        if self._session is None:
            self._session = AsyncSession(impersonate="chrome", verify=True)
        return self._session

    async def _get(self, url: str) -> RawResponse:
        r = await self._sess().request("GET", url, stream=True, timeout=self.timeout_s, allow_redirects=True,
                                       max_redirects=self.max_redirects,
                                       headers={"Accept-Language": "en-US,en;q=0.9"})
        body = bytearray()
        truncated = False
        try:
            async for chunk in r.aiter_content():
                body.extend(chunk)
                if len(body) >= self.max_bytes:
                    truncated = True
                    break
        finally:
            await r.aclose()
        return RawResponse(url=url, final_url=str(r.url), status=r.status_code,
                           content_type=r.headers.get("content-type", ""), body=bytes(body[: self.max_bytes]),
                           truncated=truncated)

    async def get(self, url: str) -> RawResponse:
        try:
            return await asyncio.wait_for(self._get(url), self.timeout_s + 1)
        except asyncio.TimeoutError as exc:
            raise FetchError("timeout") from exc
        except Exception as exc:  # curl errors: DNS, TLS, too many redirects, reset
            msg = str(exc)
            if "redirect" in msg.lower():
                raise FetchError("too_many_redirects") from exc
            raise FetchError(f"{type(exc).__name__}: {msg[:160]}") from exc

    async def get_text(self, url: str) -> tuple[int, str]:
        raw = await self.get(url)
        return raw.status, raw.text()

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None
