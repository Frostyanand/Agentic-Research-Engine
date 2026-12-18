import json

import httpx
import pytest
import respx

from research_engine.core_activity import CoreActivityLease

pytestmark = pytest.mark.unit


@respx.mock
async def test_lease_held_only_while_jobs_run():
    acq = respx.post("http://core.test/v1/runtime/acquire").mock(
        return_value=httpx.Response(200, json={"ok": True, "lease_id": "L9"}))
    rel = respx.post("http://core.test/v1/runtime/release").mock(return_value=httpx.Response(200, json={"ok": True}))
    a = CoreActivityLease("http://core.test")
    await a.job_started()
    await a.job_started()
    body = json.loads(acq.calls.last.request.content)
    assert acq.call_count == 1 and body["engine"] == "managed-worker" and body["vram_est_mb"] == 0
    await a.job_finished()
    assert not rel.called and a.lease_id == "L9"
    await a.job_finished()
    assert rel.called and a.lease_id is None


async def test_core_down_is_harmless():
    a = CoreActivityLease("http://127.0.0.1:1")
    await a.job_started()
    await a.job_finished()
    assert a.lease_id is None
