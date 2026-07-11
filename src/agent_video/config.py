from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


def _resolve_path(value: str, project_root: Path) -> str:
    path = Path(value)
    if path.is_absolute():
        return str(path)
    return str(project_root / path)


def load_config(config_path: Path, project_root: Path) -> dict[str, Any]:
    if not config_path.is_absolute():
        config_path = project_root / config_path
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with config_path.open("r", encoding="utf-8") as file:
        config = yaml.safe_load(file) or {}

    for key in ("input_dir", "output_dir", "temp_dir", "log_dir", "prompt_dir"):
        if key in config.get("paths", {}):
            config["paths"][key] = _resolve_path(config["paths"][key], project_root)

    concurrency = config.get("concurrency", {})
    if "runtime_metrics_file" in concurrency:
        concurrency["runtime_metrics_file"] = _resolve_path(concurrency["runtime_metrics_file"], project_root)

    return config
