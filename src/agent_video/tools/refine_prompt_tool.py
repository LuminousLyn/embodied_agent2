from __future__ import annotations

from agent_video.state import WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import current_start_frame, current_subtask, refresh_execution_state


class RefinePromptTool:
    def __init__(self, context: ToolContext) -> None:
        self.context = context

    def run(self, state: WorkflowState) -> None:
        subtask = current_subtask(state)
        start_frame = current_start_frame(state)
        subtask.start_frame = str(start_frame)
        subtask.prompt_attempts += 1
        step_dir = self.context.run_dir / "tasks" / f"task_{subtask.seq:03d}"
        prompt_path = step_dir / f"prompt_attempt_{subtask.prompt_attempts:03d}.txt"

        refined = self.context.refiner.run(
            image_path=start_frame,
            instruction=state.instruction,
            scene_memory=state.scene_memory,
            all_subtasks=state.subtasks,
            current_subtask=subtask,
            output_path=prompt_path,
        )
        subtask.refined_prompt = refined
        subtask.video_prompt_base = refined
        subtask.prompt_path = str(prompt_path)
        subtask.repaired_prompt = None
        subtask.status = "prompt_ready"
        state.runtime.status = "prompt_ready"
        refresh_execution_state(state)
