"""Small text helpers: URL normalisation, tokenising, token estimates, simhash."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|igshid|ref_src|_hsenc|_hsmi)$", re.I)
_WORD = re.compile(r"[a-z0-9]+(?:['.][a-z0-9]+)*", re.I)
STOPWORDS = frozenset(
    "a an and are as at be been but by can did do does for from had has have how i if in into is it its "
    "of on or that the their them then there these they this to was were what when where which who why "
    "will with would you your about than also not no so such we our us".split()
)


def normalize_url(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    scheme = (parts.scheme or "http").lower()
    host = (parts.hostname or "").lower()
    if parts.port and not ((scheme == "http" and parts.port == 80) or (scheme == "https" and parts.port == 443)):
        host = f"{host}:{parts.port}"
    path = parts.path or ""
    if path.endswith("/"):
        path = path.rstrip("/")
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.match(k)])
    return urlunsplit((scheme, host, path, query, ""))


def domain_of(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def tokenize(text: str, *, drop_stopwords: bool = True) -> list[str]:
    words = [w.lower() for w in _WORD.findall(text or "")]
    if drop_stopwords:
        words = [w for w in words if w not in STOPWORDS]
    return words


def estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // 4)


def truncate_tokens(text: str, max_tokens: int) -> str:
    limit = max_tokens * 4
    if len(text) <= limit:
        return text
    cut = text[:limit]
    stop = max(cut.rfind(". "), cut.rfind("\n"))
    return (cut[: stop + 1] if stop > limit * 0.6 else cut).rstrip() + " …"


def simhash(text: str, bits: int = 64) -> int:
    weights = [0] * bits
    tokens = tokenize(text)
    shingles = [" ".join(tokens[i : i + 3]) for i in range(max(1, len(tokens) - 2))] or [""]
    for sh in shingles:
        h = int.from_bytes(hashlib.blake2b(sh.encode(), digest_size=8).digest(), "big")
        for i in range(bits):
            weights[i] += 1 if (h >> i) & 1 else -1
    return sum(1 << i for i, w in enumerate(weights) if w > 0)


def near_duplicate(a: str, b: str, max_distance: int = 3) -> bool:
    return bin(simhash(a) ^ simhash(b)).count("1") <= max_distance


def jaccard(a: str, b: str) -> float:
    sa, sb = set(tokenize(a)), set(tokenize(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "ignore")).hexdigest()
