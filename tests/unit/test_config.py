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
    assert s.keys["brave"] == ["x"]
    assert s.redacted()["keys"]["brave"] == "1 key(s)"


def test_overrides_win():
    s = load_settings({"rank": {"use_reranker": False}})
    assert s.rank.use_reranker is False


def test_workspace_override(monkeypatch, tmp_path):
    monkeypatch.setenv("RESEARCH_WORKSPACE", str(tmp_path / "ws"))
    assert paths.workspace() == tmp_path / "ws"
    assert (tmp_path / "ws").is_dir()


def test_local_model_follows_master_runtime(monkeypatch, tmp_path):
    import json

    root = tmp_path / "fabric"
    (root / "core").mkdir(parents=True)
    (root / "modules").mkdir()
    (root / "app").mkdir()
    (root / "app" / "runtime.json").write_text(json.dumps({"modes": {"command": {
        "tag": "ornith-uncensored:9b", "num_ctx": 8192, "models_dir": "modules/Portable_Agentic-dev-kit/models"}}}))
    monkeypatch.setattr(paths, "fabric_root", lambda: root)
    s = load_settings()
    assert s.llm.local_model == "ornith-uncensored:9b" and s.llm.local_num_ctx == 8192
    assert s.llm.local_models_dir.endswith("Portable_Agentic-dev-kit\\models") or \
        s.llm.local_models_dir.endswith("Portable_Agentic-dev-kit/models")


def test_local_model_fallback_and_explicit(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "fabric_root", lambda: None)
    s = load_settings()
    assert s.llm.local_model == "qwen3.5:9b" and s.llm.local_num_ctx == 8192
    s2 = load_settings({"llm": {"local_model": "x:1", "local_num_ctx": 4096}})
    assert s2.llm.local_model == "x:1" and s2.llm.local_num_ctx == 4096


def test_cloud_url_from_port_file(monkeypatch, tmp_path):
    root = tmp_path / "fabric"
    (root / "core").mkdir(parents=True)
    pf = root / "modules" / "cloud-router" / "logs"
    pf.mkdir(parents=True)
    (pf / "cloud_router.port").write_text("11438\n")
    monkeypatch.setattr(paths, "fabric_root", lambda: root)
    assert load_settings().llm.cloud_url == "http://127.0.0.1:11438"
    assert load_settings({"llm": {"cloud_url": "http://x:1"}}).llm.cloud_url == "http://x:1"
