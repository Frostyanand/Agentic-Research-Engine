"""Workspace and module path resolution (fabric mode vs standalone)."""

from __future__ import annotations

import os
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent.parent


def fabric_root() -> Path | None:
    """Return the Jarvis-Automation-Fabric root if this module sits in <fabric>/modules/<name>/."""
    candidate = MODULE_DIR.parent.parent
    if (candidate / "core").is_dir() and (candidate / "modules").is_dir():
        return candidate
    return None


def workspace() -> Path:
    env = os.environ.get("RESEARCH_WORKSPACE")
    if env:
        path = Path(env)
    else:
        root = fabric_root()
        path = root / "workspaces" / "research-engine" if root else MODULE_DIR / "workspace"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    p = workspace() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_dir() -> Path:
    p = Path(os.environ.get("RESEARCH_MODELS_DIR", MODULE_DIR / ".models"))
    p.mkdir(parents=True, exist_ok=True)
    return p
