import os

import pytest


@pytest.fixture(autouse=True)
def _isolated_workspace(tmp_path, monkeypatch):
    if not os.environ.get("RESEARCH_TEST_REAL_WORKSPACE"):
        monkeypatch.setenv("RESEARCH_WORKSPACE", str(tmp_path / "workspace"))
    if not os.environ.get("RESEARCH_TEST_KEEP_KEYS"):
        from research_engine import config

        for env in config.KEY_ENV.values():
            monkeypatch.delenv(env, raising=False)
            monkeypatch.delenv(env + "S", raising=False)
        # never read the developer's real keys.toml during tests
        monkeypatch.setattr(config, "keys_files", lambda: [tmp_path / "workspace" / config.KEYS_FILE])
    yield


@pytest.fixture(scope="session")
def site():
    from tests.site import SiteServer

    with SiteServer() as s:
        yield s
