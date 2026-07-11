from __future__ import annotations

from pathlib import Path

from agent_video.state import WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import current_subtask, refresh_execution_state


class ValidationTool:
    def __init__(self, context: ToolContext) -> None:
        self.context = context

    def run(self, state: WorkflowState) -> None:
        subtask = current_subtask(state)
        if not subtask.end_frame:
            raise RuntimeError(f"Subtask {subtask.seq} has no tail frame")

        if not self.context.config["agent"].get("enable_visual_evaluation", True):
            result = {
                "passed": True,
                "failure_type": "none",
                "failure_types": [],
                "failed_dimensions": [],
                "issues": [],
                "overall_fix": "visual evaluation disabled",
                "suggested_action": "continue",
                "llm_decision_valid": True,
                "normalization_errors": [],
                "normalization_warnings": [],
            }
        else:
            evaluation_path = self.context.run_dir / "tasks" / f"task_{subtask.seq:03d}" / f"validation_{subtask.video_attempts:03d}.json"
            if not subtask.video_path:
                raise RuntimeError(f"Subtask {subtask.seq} has no video for visual evaluation")
            result = self.context.evaluator.evaluate(
                video_path=Path(subtask.video_path),
                scene_memory=state.scene_memory,
                subtask=subtask,
                output_path=evaluation_path,
            )
            subtask.evaluation_path = str(evaluation_path)

        subtask.evaluation = result
        subtask.validation_history.append(result)
        subtask.status = "validation_ready"
        state.runtime.status = "validation_ready"
        refresh_execution_state(state)
