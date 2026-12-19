"""Skills for the strong (cloud) planner and writer.

A skill is a markdown file `registry/skills/<name>/SKILL.md` in the Jarvis fabric (frontmatter + body). The registry
is the single place where the master, CLI agents and this engine get their working guidance. Skills only add
guidance to the planner and writer prompts; every hard rule (budgets, citations, verification) stays in code, so a
missing or ignored skill can lower quality but never break a run.

Which skills apply: env RESEARCH_SKILLS (comma list, empty string disables), default "deep-research".
Where the registry is: env JARVIS_REGISTRY, else the nearest ancestor folder that contains registry/skills.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

DEFAULT_SKILLS = ("deep-research",)
MAX_CHARS = 3500


def _registry_dir() -> Path | None:
    env = os.environ.get("JARVIS_REGISTRY")
    if env and (Path(env) / "skills").is_dir():
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "registry" / "skills").is_dir():
            return parent / "registry"
    return None


def active_skills() -> tuple[str, ...]:
    raw = os.environ.get("RESEARCH_SKILLS")
    if raw is None:
        return DEFAULT_SKILLS
    return tuple(s.strip() for s in raw.split(",") if s.strip())


@lru_cache(maxsize=32)
def _load(name: str, registry: str | None) -> str:
    if not registry or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
        return ""
    path = Path(registry) / "skills" / name / "SKILL.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text.strip(), re.S)
    if not m:
        return ""
    meta, body = m.group(1), m.group(2).strip()
    # Only skills that declare they run on a cloud model are used here.
    runs = re.search(r"^runs_on\s*:\s*(.*)$", meta, re.M)
    if not runs or "cloud" not in runs.group(1):
        return ""
    return body[:MAX_CHARS]


def skills_text(names: tuple[str, ...] | None = None) -> str:
    """Concatenated bodies of the active cloud skills, or "" when none apply."""
    reg = _registry_dir()
    reg_s = str(reg) if reg else None
    parts = [t for n in (names if names is not None else active_skills()) if (t := _load(n, reg_s))]
    return "\n\n".join(parts)


def with_skills(prompt: str) -> str:
    """Append the skill guidance to a prompt (no-op when no skill applies)."""
    extra = skills_text()
    if not extra:
        return prompt
    return f"{prompt}\n\nProtocol guidance (follow it where it applies; the rules above still win):\n{extra}"
