"""Settings: package defaults <- workspace config.toml <- environment <- explicit overrides."""

from __future__ import annotations

import copy
import os
import tomllib
from importlib import resources
from typing import Any

from . import paths

KEY_ENV = {
    "brave": "BRAVE_API_KEY",
    "tavily": "TAVILY_API_KEY",
    "exa": "EXA_API_KEY",
    "serper": "SERPER_API_KEY",
    "jina": "JINA_API_KEY",
}


class Section:
    """Attribute access over a nested dict (settings.fetch.timeout_s)."""

    def __init__(self, data: dict[str, Any]):
        self._data = data

    def __getattr__(self, name: str) -> Any:
        try:
            value = self._data[name]
        except KeyError as exc:
            raise AttributeError(name) from exc
        return Section(value) if isinstance(value, dict) else value

    def get(self, name: str, default: Any = None) -> Any:
        value = self._data.get(name, default)
        return Section(value) if isinstance(value, dict) else value

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)


class Settings(Section):
    @property
    def keys(self) -> dict[str, str]:  # type: ignore[override]
        return dict(self._data.get("keys", {}))

    def redacted(self) -> dict[str, Any]:
        data = self.as_dict()
        data["keys"] = {k: ("set" if v else "") for k, v in data.get("keys", {}).items()}
        if data.get("llm", {}).get("cloud_api_key"):
            data["llm"]["cloud_api_key"] = "set"
        return data


def _deep_merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _coerce(raw: str, current: Any) -> Any:
    if isinstance(current, bool):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(current, int):
        return int(raw)
    if isinstance(current, float):
        return float(raw)
    if isinstance(current, list):
        return [p.strip() for p in raw.split(",") if p.strip()]
    return raw


def _env_layer(data: dict) -> None:
    for name, raw in os.environ.items():
        if not name.startswith("RESEARCH_") or "__" not in name:
            continue
        parts = name[len("RESEARCH_"):].lower().split("__")
        node = data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                break
        else:
            node[parts[-1]] = _coerce(raw, node.get(parts[-1], ""))
    for key, env in KEY_ENV.items():
        if os.environ.get(env):
            data.setdefault("keys", {})[key] = os.environ[env]


def load_settings(overrides: dict | None = None) -> Settings:
    text = resources.files("research_engine").joinpath("default.toml").read_text(encoding="utf-8")
    data = tomllib.loads(text)
    user_cfg = paths.workspace() / "config.toml"
    if user_cfg.exists():
        _deep_merge(data, tomllib.loads(user_cfg.read_text(encoding="utf-8")))
    _env_layer(data)
    if overrides:
        _deep_merge(data, copy.deepcopy(overrides))
    return Settings(data)
