"""Time / page / LLM-call budget shared by a research run (beast mode triggers when exhausted)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class Budget:
    max_seconds: float = 240.0
    max_pages: int = 30
    max_llm_calls: int = 60
    started: float = field(default_factory=time.monotonic)
    pages: int = 0
    llm_calls: int = 0

    def spend_page(self, n: int = 1) -> None:
        self.pages += n

    def spend_llm(self, n: int = 1) -> None:
        self.llm_calls += n

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    @property
    def pages_left(self) -> int:
        return max(0, self.max_pages - self.pages)

    @property
    def exhausted(self) -> bool:
        return self.elapsed >= self.max_seconds or self.pages >= self.max_pages or self.llm_calls >= self.max_llm_calls

    @property
    def remaining_fraction(self) -> float:
        parts = [
            1 - self.elapsed / self.max_seconds if self.max_seconds else 0,
            1 - self.pages / self.max_pages if self.max_pages else 0,
            1 - self.llm_calls / self.max_llm_calls if self.max_llm_calls else 0,
        ]
        return max(0.0, min(parts))

    def as_dict(self) -> dict:
        return {"elapsed_s": round(self.elapsed, 1), "pages": self.pages, "llm_calls": self.llm_calls,
                "max_seconds": self.max_seconds, "max_pages": self.max_pages, "max_llm_calls": self.max_llm_calls}
