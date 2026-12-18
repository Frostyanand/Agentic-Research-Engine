import pytest

from research_engine import paths
from research_engine.config import load_settings

pytestmark = pytest.mark.unit


def test_defaults_load():
    s = load_settings()
    assert s.service.port == 11470
    assert s.fetch.respect_robots is True
    assert "ddgs" in s.search.providers


def test_env_override(monkeypatch):
    monkeypatch.setenv("RESEARCH_SERVICE__PORT", "11999")
    monkeypatch.setenv("RESEARCH_FETCH__RESPECT_ROBOTS", "false")
    monkeypatch.setenv("BRAVE_API_KEY", "x")
    s = load_settings()
    assert s.service.port == 11999
    assert s.fetch.respect_robots is False
    assert s.keys["brave"] == "x"
    assert s.redacted()["keys"]["brave"] == "set"


def test_overrides_win():
    s = load_settings({"rank": {"use_reranker": False}})
    assert s.rank.use_reranker is False


def test_workspace_override(monkeypatch, tmp_path):
    monkeypatch.setenv("RESEARCH_WORKSPACE", str(tmp_path / "ws"))
    assert paths.workspace() == tmp_path / "ws"
    assert (tmp_path / "ws").is_dir()
