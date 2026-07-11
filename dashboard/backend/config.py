"""Dashboard configuration loader.

只负责：加载 dashboard.yaml，并按需加载被其引用的主项目 config/default.yaml。
不在此处定义任何业务参数常量（阈值 / 预算 / 路径），全部来自配置文件。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml


def _ensure_src_on_path(project_root: Path) -> None:
    src = str(project_root / "src")
    if src not in sys.path:
        sys.path.insert(0, src)


def load_dashboard_config(dashboard_config_path: Path, project_root: Path) -> dict[str, Any]:
    """Load dashboard.yaml and merge the referenced project config under key ``project``."""
    if not dashboard_config_path.is_absolute():
        dashboard_config_path = project_root / dashboard_config_path
    if not dashboard_config_path.exists():
        raise FileNotFoundError(f"Dashboard config not found: {dashboard_config_path}")

    with dashboard_config_path.open("r", encoding="utf-8") as file:
        config: dict[str, Any] = yaml.safe_load(file) or {}

    project_config_rel = config.get("project_config", "config/default.yaml")

    _ensure_src_on_path(project_root)
    from agent_video.config import load_config  # noqa: E402  (path bootstrap first)

    config["project"] = load_config(Path(project_config_rel), project_root=project_root)
    config["_project_root"] = str(project_root)
    return config
