from __future__ import annotations

from pathlib import Path

from agent_video.state import WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import current_start_frame, current_subtask, refresh_execution_state
from agent_video.utils.prompt_format import parse_suggested_duration, set_suggested_duration


class RetryPromptTool:
    def __init__(self, context: ToolContext) -> None:
        self.context = context

    def run(self, state: WorkflowState, recovery: dict | None = None) -> None:
        subtask = current_subtask(state)
        start_frame = Path(subtask.start_frame) if subtask.start_frame else current_start_frame(state)
        subtask.prompt_attempts += 1
        subtask.repair_attempts += 1
        repair_path = self.context.run_dir / "tasks" / f"task_{subtask.seq:03d}" / f"repair_{subtask.repair_attempts:03d}.txt"
        previous_prompt = subtask.refined_prompt or ""
        repaired = self.context.repairer.repair_prompt(
            image_path=start_frame,
            scene_memory=state.scene_memory,
            subtask=subtask,
            previous_prompt=previous_prompt,
            output_path=repair_path,
            recovery=recovery,
        )
        duration_delta = int((recovery or {}).get("duration_delta_seconds", 0))
        if duration_delta:
            current_duration = parse_suggested_duration(
                previous_prompt,
                int(self.context.config["video"]["default_duration_seconds"]),
            )
            max_duration = int(self.context.config["video"].get("max_duration_seconds", 30))
            repaired = set_suggested_duration(repaired, min(max_duration, current_duration + duration_delta))
            repair_path.write_text(repaired, encoding="utf-8")
        subtask.recovery_history.append(recovery or {})
        subtask.repaired_prompt = repaired
        subtask.refined_prompt = repaired
        subtask.video_prompt_base = repaired
        subtask.prompt_path = str(repair_path)
        subtask.video_path = None
        subtask.end_frame = None
        subtask.evaluation = {}
        subtask.status = "prompt_ready"
        state.runtime.status = "prompt_ready"
        refresh_execution_state(state)
