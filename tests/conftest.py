import os

import pytest


@pytest.fixture(autouse=True)
def _isolated_workspace(tmp_path, monkeypatch):
    if not os.environ.get("RESEARCH_TEST_REAL_WORKSPACE"):
        monkeypatch.setenv("RESEARCH_WORKSPACE", str(tmp_path / "workspace"))
    for env in ("BRAVE_API_KEY", "TAVILY_API_KEY", "EXA_API_KEY", "SERPER_API_KEY", "JINA_API_KEY"):
        if not os.environ.get("RESEARCH_TEST_KEEP_KEYS"):
            monkeypatch.delenv(env, raising=False)
    yield


@pytest.fixture(scope="session")
def site():
    from tests.site import SiteServer

    with SiteServer() as s:
        yield s
