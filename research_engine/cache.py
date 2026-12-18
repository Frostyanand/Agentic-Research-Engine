"""SQLite cache for fetched pages, search responses and finished jobs (WAL, thread-safe)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .models import FetchResult, JobStatus, SearchResponse
from .textutil import normalize_url

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (url TEXT PRIMARY KEY, fetched REAL NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS searches (key TEXT PRIMARY KEY, fetched REAL NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, created REAL NOT NULL, data TEXT NOT NULL);
"""


class Cache:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(_SCHEMA)

    def _get(self, table: str, key_col: str, key: str, max_age_s: float) -> str | None:
        with self._lock:
            row = self._db.execute(f"SELECT fetched, data FROM {table} WHERE {key_col}=?", (key,)).fetchone()
        if not row or (max_age_s >= 0 and time.time() - row[0] > max_age_s):
            return None
        return row[1]

    def _put(self, table: str, key_col: str, key: str, data: str) -> None:
        with self._lock:
            self._db.execute(f"INSERT OR REPLACE INTO {table}({key_col}, fetched, data) VALUES (?,?,?)",
                             (key, time.time(), data))
            self._db.commit()

    def get_page(self, url: str, max_age_s: float) -> FetchResult | None:
        raw = self._get("pages", "url", normalize_url(url), max_age_s)
        if raw is None:
            return None
        res = FetchResult.model_validate_json(raw)
        res.via = "cache"
        return res

    def put_page(self, result: FetchResult) -> None:
        if result.ok:
            self._put("pages", "url", normalize_url(result.url), result.model_dump_json())

    def get_search(self, key: str, max_age_s: float) -> SearchResponse | None:
        raw = self._get("searches", "key", key, max_age_s)
        if raw is None:
            return None
        res = SearchResponse.model_validate_json(raw)
        res.cached = True
        return res

    def put_search(self, key: str, response: SearchResponse) -> None:
        if response.hits:
            self._put("searches", "key", key, response.model_dump_json())

    def put_job(self, job: JobStatus) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO jobs(id, created, data) VALUES (?,?,?)",
                             (job.id, job.created, job.model_dump_json()))
            self._db.commit()

    def get_job(self, job_id: str) -> JobStatus | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM jobs WHERE id=?", (job_id,)).fetchone()
        return JobStatus.model_validate_json(row[0]) if row else None

    def stats(self) -> dict:
        with self._lock:
            return {t: self._db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("pages", "searches", "jobs")}

    def close(self) -> None:
        with self._lock:
            self._db.close()


def search_key(query: str, focus: str, time_range: str | None, max_results: int, providers: list[str]) -> str:
    return json.dumps([query.strip().lower(), focus, time_range, max_results, sorted(providers)])
