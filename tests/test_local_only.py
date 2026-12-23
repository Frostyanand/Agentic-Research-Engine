"""A web page open on this computer must not be able to use the engine."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from research_engine.local_only import LocalOnly

app = FastAPI()
app.add_middleware(LocalOnly)


@app.get("/health")
def health():
    return {"ok": True}


def status(**headers):
    return TestClient(app, base_url="http://127.0.0.1:1").get("/health", headers=headers).status_code


def test_foreign_pages_and_rebound_names_are_refused():
    for origin in ["https://evil.example", "http://localhost.evil.example", "null"]:
        assert status(origin=origin) == 403
    assert status(host="evil.example") == 403


def test_local_callers_work():
    assert status() == 200
    assert status(origin="http://127.0.0.1:5173") == 200
    assert status(origin="http://tauri.localhost", host="localhost:9") == 200
