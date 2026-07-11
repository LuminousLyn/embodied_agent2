from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class SceneMemory:
    objects: list[dict[str, Any]] = field(default_factory=list)
    subjects: list[dict[str, Any]] = field(default_factory=list)
    robot: dict[str, Any] = field(default_factory=dict)
    camera: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


@dataclass
class SubtaskState:
    seq: int
    goal: str
    status: str = "pending"
    attempts: int = 0
    prompt_attempts: int = 0
    repair_attempts: int = 0
    video_attempts: int = 0
    video_retry_attempts: int = 0
    start_frame: str | None = None
    end_frame: str | None = None
    prompt_path: str | None = None
    refined_prompt: str | None = None
    video_prompt_base: str | None = None
    repaired_prompt: str | None = None
    video_path: str | None = None
    evaluation_path: str | None = None
    evaluation: dict[str, Any] = field(default_factory=dict)
    validation_history: list[dict[str, Any]] = field(default_factory=list)
    recovery_history: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass
class PlanningState:
    objects: list[dict[str, Any]] = field(default_factory=list)
    subjects: list[dict[str, Any]] = field(default_factory=list)
    subtasks: list[dict[str, Any]] = field(default_factory=list)
    global_plan: dict[str, Any] = field(default_factory=dict)
    global_plan_path: str | None = None
    plan_version: int = 0


@dataclass
class ExecutionState:
    current_task: dict[str, Any] | None = None
    current_prompt: str | None = None
    current_video: str | None = None
    current_frame: str | None = None
    finished_task: list[int] = field(default_factory=list)
    remaining_task: list[int] = field(default_factory=list)


@dataclass
class RuntimeState:
    retry_count: int = 0
    replan_count: int = 0
    running_time_seconds: float = 0.0
    cost: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    status: str = "created"
    last_action: str | None = None
    last_decision: str | None = None
    checkpoint_index: int = 0
    action_history: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class WorkflowState:
    task_id: str
    instruction: str
    initial_frame: str
    status: str = "created"
    current_index: int = 0
    global_plan_path: str | None = None
    final_video_path: str | None = None
    scene_memory: SceneMemory = field(default_factory=SceneMemory)
    subtasks: list[SubtaskState] = field(default_factory=list)
    planning: PlanningState = field(default_factory=PlanningState)
    execution: ExecutionState = field(default_factory=ExecutionState)
    runtime: RuntimeState = field(default_factory=RuntimeState)
    artifacts: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkflowState":
        subtasks = []
        for item in data.get("subtasks", []):
            payload = dict(item)
            if "video_retry_attempts" not in payload:
                payload["video_retry_attempts"] = sum(
                    1
                    for recovery in payload.get("recovery_history", [])
                    if isinstance(recovery, dict)
                    and recovery.get("suggested_action") == "retry_video"
                )
            subtasks.append(SubtaskState(**payload))
        return cls(
            task_id=data["task_id"],
            instruction=data.get("instruction", ""),
            initial_frame=data["initial_frame"],
            status=data.get("status", "created"),
            current_index=data.get("current_index", 0),
            global_plan_path=data.get("global_plan_path"),
            final_video_path=data.get("final_video_path"),
            scene_memory=SceneMemory(**data.get("scene_memory", {})),
            subtasks=subtasks,
            planning=PlanningState(**data.get("planning", {})),
            execution=ExecutionState(**data.get("execution", {})),
            runtime=RuntimeState(**data.get("runtime", {})),
            artifacts=data.get("artifacts", {}),
            errors=data.get("errors", []),
        )


def state_path(output_dir: Path, task_id: str) -> Path:
    return output_dir / task_id / "state.json"
