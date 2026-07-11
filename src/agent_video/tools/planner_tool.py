from __future__ import annotations

from pathlib import Path

from agent_video.state import WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import refresh_execution_state
from agent_video.utils.json_utils import read_json


class PlannerTool:
    def __init__(self, context: ToolContext) -> None:
        self.context = context

    def run(self, state: WorkflowState, image_path: Path | None = None, instruction_suffix: str = "") -> None:
        cfg = self.context.config
        state.status = "planning"
        state.runtime.status = "planning"
        plan_version = state.planning.plan_version + 1
        plan_path = self.context.run_dir / "tasks" / f"global_plan_v{plan_version:03d}.json"
        source_image = image_path or Path(state.initial_frame)
        instruction = state.instruction
        if instruction_suffix:
            instruction = f"{instruction}\n\n额外规划要求：{instruction_suffix}"

        memory, subtasks = self.context.planner.run(
            image_path=source_image,
            instruction=instruction,
            output_path=plan_path,
            max_subtasks=cfg["agent"]["max_subtasks"],
        )

        state.scene_memory = memory
        state.subtasks = subtasks
        state.global_plan_path = str(plan_path)
        state.planning.objects = memory.objects
        state.planning.subjects = memory.subjects
        state.planning.subtasks = [item.raw for item in subtasks]
        state.planning.global_plan = read_json(plan_path)
        state.planning.global_plan_path = str(plan_path)
        state.planning.plan_version = plan_version
        state.status = "planned"
        state.runtime.status = "planned"
        refresh_execution_state(state)
