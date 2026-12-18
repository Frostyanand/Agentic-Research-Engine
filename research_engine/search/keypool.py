"""Per-provider API key pools: round-robin, per-key cooldown on 429 / auth / credit errors, automatic failover.

A key that hits a rate limit cools down (Retry-After if given, else 60 s, growing on repeats); a rejected key
(401/403) is parked for an hour; an out-of-credit key (402) for six hours. Search moves to the next healthy key and
only fails when every key of the provider is cooling down."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import httpx


class AllKeysCoolingDown(Exception):
    def __init__(self, provider: str, retry_in: float):
        super().__init__(f"{provider}: all keys cooling down (next in {retry_in:.0f}s)")
        self.retry_in = retry_in


@dataclass
class _KeyState:
    key: str
    until: float = 0.0
    strikes: int = 0
    reason: str = ""
    uses: int = 0


@dataclass
class KeyPool:
    provider: str
    keys: list[str] = field(default_factory=list)

    def __post_init__(self):
        seen, states = set(), []
        for k in self.keys:
            k = (k or "").strip()
            if k and k not in seen:
                seen.add(k)
                states.append(_KeyState(k))
        self._states = states
        self._next = 0

    def __bool__(self) -> bool:
        return bool(self._states)

    def __len__(self) -> int:
        return len(self._states)

    def acquire(self) -> str:
        if not self._states:
            raise AllKeysCoolingDown(self.provider, 0)
        now = time.monotonic()
        n = len(self._states)
        for i in range(n):
            st = self._states[(self._next + i) % n]
            if st.until <= now:
                self._next = (self._next + i + 1) % n
                st.uses += 1
                return st.key
        raise AllKeysCoolingDown(self.provider, min(s.until for s in self._states) - now)

    def _state(self, key: str) -> _KeyState | None:
        return next((s for s in self._states if s.key == key), None)

    def report(self, key: str, status: int, retry_after: float | None = None) -> None:
        st = self._state(key)
        if st is None:
            return
        if status == 429:
            st.strikes += 1
            st.until = time.monotonic() + (retry_after or min(900, 60 * 2 ** (st.strikes - 1)))
            st.reason = "rate_limited"
        elif status in (401, 403):
            st.until = time.monotonic() + 3600
            st.reason = "rejected"
        elif status == 402:
            st.until = time.monotonic() + 6 * 3600
            st.reason = "out_of_credit"
        elif 200 <= status < 300:
            st.strikes = 0
            st.reason = ""

    def status(self) -> list[dict]:
        now = time.monotonic()
        return [{"key": f"…{s.key[-4:]}" if len(s.key) > 6 else "…", "cooling_s": max(0, round(s.until - now)),
                 "reason": s.reason, "uses": s.uses} for s in self._states]


def retry_after_s(resp: httpx.Response) -> float | None:
    v = resp.headers.get("retry-after")
    if not v:
        return None
    try:
        return max(1.0, float(v))
    except ValueError:
        return None


async def with_pool(pool: KeyPool, call):
    """Run `await call(key)`, rotating to the next key on 429/401/402/403 until one works or all cool down."""
    last: Exception | None = None
    for _ in range(max(1, len(pool))):
        key = pool.acquire()
        try:
            result = await call(key)
            pool.report(key, 200)
            return result
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code in (401, 402, 403, 429):
                pool.report(key, code, retry_after_s(exc.response))
                last = exc
                continue
            raise
    raise last or AllKeysCoolingDown(pool.provider, 0)
