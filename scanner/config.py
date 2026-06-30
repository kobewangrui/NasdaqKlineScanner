from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
from typing import Any

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    env_config = os.getenv("NASDAQ_KLINE_CONFIG")
    if env_config and Path(path) == DEFAULT_CONFIG_PATH:
        config_path = Path(env_config)
    else:
        config_path = Path(path)
    if not config_path.exists():
        return {}

    with config_path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    return data


def deep_get(config: dict[str, Any], path: str, default: Any = None) -> Any:
    node: Any = config
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def with_overrides(config: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    next_config = deepcopy(config)
    for dotted_path, value in overrides.items():
        parts = dotted_path.split(".")
        node = next_config
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    return next_config
