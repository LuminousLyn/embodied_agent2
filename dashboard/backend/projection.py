"""State projection: 安全读取 state.json，半写入时回退到最新完整 checkpoint。

主项目的 write_json 是非原子写（直接 write_text），实时监控时可能读到半截 JSON。
策略：
1. 优先读 state.json；解析失败或缺关键字段 → 视为半写入。
2. 回退到 checkpoints/ 下按 checkpoint_index 最新且可完整解析的快照。
3. 附带 meta：数据来源（state / checkpoint_NNNN）、是否发生回退，供前端提示。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .paths import ObserveRoot, PathResolver

REQUIRED_KEYS = ("task_id", "subtasks", "runtime")


@dataclass
class ProjectedState:
    data: dict[str, Any]
    source: str          # "state" | "checkpoint_0007" | "none"
    fell_back: bool
    error: str | None = None

    @property
    def ok(self) -> bool:
        return bool(self.data)


def _try_load(path: Path) -> dict[str, Any] | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if not all(key in data for key in REQUIRED_KEYS):
        return None
    return data


def load_state(resolver: PathResolver, root: ObserveRoot, task_id: str) -> ProjectedState:
    state_file = resolver.state_file(root, task_id)
    primary = _try_load(state_file)
    if primary is not None:
        return ProjectedState(data=primary, source="state", fell_back=False)

    # 回退：找最新可解析的 checkpoint
    checkpoints_dir = resolver.checkpoints_dir(root, task_id)
    if checkpoints_dir.is_dir():
        for ckpt in sorted(checkpoints_dir.glob("checkpoint_*.json"), reverse=True):
            data = _try_load(ckpt)
            if data is not None:
                return ProjectedState(
                    data=data,
                    source=ckpt.stem,
                    fell_back=True,
                    error="state.json unreadable/partial; using latest checkpoint",
                )

    return ProjectedState(
        data={},
        source="none",
        fell_back=True,
        error=f"no readable state for task_id={task_id}",
    )


def run_summary(resolver: PathResolver, root: ObserveRoot, task_id: str) -> dict[str, Any]:
    """给左侧列表用的轻量摘要（只取状态标，不构建决策树）。"""
    projected = load_state(resolver, root, task_id)
    data = projected.data
    runtime = data.get("runtime", {}) if data else {}
    return {
        "task_id": task_id,
        "status": data.get("status", "unknown") if data else "unreadable",
        "runtime_status": runtime.get("status"),
        "subtask_count": len(data.get("subtasks", [])) if data else 0,
        "current_index": data.get("current_index", 0) if data else 0,
        "last_action": runtime.get("last_action"),
        "checkpoint_index": runtime.get("checkpoint_index", 0),
        "source": projected.source,
        "fell_back": projected.fell_back,
    }
