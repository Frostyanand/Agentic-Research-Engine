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
    "parallel": "PARALLEL_API_KEY",
    "keenable": "KEENABLE_API_KEY",
    "github": "GITHUB_TOKEN",
}
KEYS_FILE = "keys.toml"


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


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return [str(v).strip() for v in value if str(v).strip()]


class Settings(Section):
    @property
    def keys(self) -> dict[str, list[str]]:  # type: ignore[override]
        """provider -> list of API keys (a pool; order = preference)."""
        return {k: _as_list(v) for k, v in self._data.get("keys", {}).items()}

    def redacted(self) -> dict[str, Any]:
        data = self.as_dict()
        data["keys"] = {k: f"{len(_as_list(v))} key(s)" if _as_list(v) else "" for k, v in data.get("keys", {}).items()}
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
        for name in (env, env + "S"):  # BRAVE_API_KEY or BRAVE_API_KEYS, comma-separated for several
            if os.environ.get(name):
                data.setdefault("keys", {})[key] = _as_list(data.get("keys", {}).get(key)) + _as_list(os.environ[name])


def keys_files() -> list:
    """Key files, lowest priority first: <module>/keys.toml then <workspace>/keys.toml (both gitignored)."""
    return [paths.MODULE_DIR / KEYS_FILE, paths.workspace() / KEYS_FILE]


def _keys_layer(data: dict) -> None:
    for f in keys_files():
        if f.exists():
            raw = tomllib.loads(f.read_text(encoding="utf-8"))
            section = raw.get("keys", raw)
            for provider, value in section.items():
                if isinstance(value, (list, str)):
                    merged = _as_list(data.setdefault("keys", {}).get(provider)) + _as_list(value)
                    data["keys"][provider] = list(dict.fromkeys(merged))


def _resolve_local_model(data: dict) -> None:
    """Fill llm.local_model / local_num_ctx / local_models_dir from the master's app/runtime.json when set to auto."""
    import json

    llm = data.setdefault("llm", {})
    want_model = llm.get("local_model", "auto") in ("", "auto")
    want_ctx = not llm.get("local_num_ctx")
    mode = {}
    root = paths.fabric_root()
    if root and (want_model or want_ctx or not llm.get("local_models_dir")):
        try:
            rt = json.loads((root / "app" / "runtime.json").read_text(encoding="utf-8"))
            mode = (rt.get("modes") or {}).get(llm.get("master_mode", "command"), {}) or {}
        except (OSError, ValueError):
            mode = {}
    if want_model:
        llm["local_model"] = mode.get("tag") or llm.get("fallback_model", "qwen3.5:9b")
        llm["local_model_source"] = "app/runtime.json" if mode.get("tag") else "fallback"
    if want_ctx:
        llm["local_num_ctx"] = int(mode.get("num_ctx") or 8192)
    if not llm.get("local_models_dir") and mode.get("models_dir") and root:
        llm["local_models_dir"] = str((root / mode["models_dir"]).resolve())
    elif llm.get("local_models_dir") and root and not os.path.isabs(llm["local_models_dir"]):
        llm["local_models_dir"] = str((root / llm["local_models_dir"]).resolve())


def _resolve_cloud_url(data: dict) -> None:
    llm = data.setdefault("llm", {})
    if llm.get("cloud_url", "auto") not in ("", "auto"):
        return
    port = 11437
    root = paths.fabric_root()
    if root:
        pf = root / "modules" / "cloud-router" / "logs" / "cloud_router.port"
        try:
            port = int(pf.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pass
    llm["cloud_url"] = f"http://127.0.0.1:{port}"


def load_settings(overrides: dict | None = None) -> Settings:
    text = resources.files("research_engine").joinpath("default.toml").read_text(encoding="utf-8")
    data = tomllib.loads(text)
    user_cfg = paths.workspace() / "config.toml"
    if user_cfg.exists():
        _deep_merge(data, tomllib.loads(user_cfg.read_text(encoding="utf-8")))
    _keys_layer(data)
    _env_layer(data)
    if overrides:
        _deep_merge(data, copy.deepcopy(overrides))
    _resolve_local_model(data)
    _resolve_cloud_url(data)
    return Settings(data)
