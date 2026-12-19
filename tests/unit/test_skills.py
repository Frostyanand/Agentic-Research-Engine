from pathlib import Path

import pytest

from research_engine import skills
from research_engine.research import prompts


def _registry(tmp_path: Path, runs_on: str = "[cloud]") -> Path:
    d = tmp_path / "registry" / "skills" / "deep-research"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        f"---\nname: deep-research\ndescription: x\nruns_on: {runs_on}\n---\nAlways separate facts from estimates.\n", encoding="utf-8")
    return tmp_path / "registry"


@pytest.fixture(autouse=True)
def _clear():
    skills._load.cache_clear()
    yield
    skills._load.cache_clear()


def test_skill_reaches_planner_and_writer(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_REGISTRY", str(_registry(tmp_path)))
    monkeypatch.delenv("RESEARCH_SKILLS", raising=False)
    plan = prompts.planner_prompt("q", 5)
    assert "Always separate facts from estimates." in plan
    assert plan.index("Protocol guidance") < plan.index("Return ONLY JSON")  # guidance before the output instruction
    assert "Always separate facts from estimates." in prompts.writer_system()


def test_disabled_or_missing_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_REGISTRY", str(_registry(tmp_path)))
    monkeypatch.setenv("RESEARCH_SKILLS", "")
    assert "Protocol guidance" not in prompts.planner_prompt("q", 5)
    monkeypatch.delenv("RESEARCH_SKILLS")
    monkeypatch.setenv("JARVIS_REGISTRY", str(tmp_path / "nowhere"))
    monkeypatch.setattr(skills, "_registry_dir", lambda: None)
    assert skills.skills_text() == ""


def test_master_only_skill_is_not_used_by_the_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_REGISTRY", str(_registry(tmp_path, "[master]")))
    monkeypatch.delenv("RESEARCH_SKILLS", raising=False)
    assert skills.skills_text() == ""


def test_bad_skill_name_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_REGISTRY", str(_registry(tmp_path)))
    assert skills.skills_text(("../etc/passwd",)) == ""
