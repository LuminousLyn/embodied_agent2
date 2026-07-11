from __future__ import annotations

from agent_video.state import SubtaskState, WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import current_subtask, refresh_execution_state
from agent_video.utils.prompt_format import parse_suggested_duration, set_suggested_duration


class RetryVideoTool:
    RETRY_MARKER = "\n\n本轮重试必须修复以下问题："

    def __init__(self, context: ToolContext) -> None:
        self.context = context

    def run(self, state: WorkflowState, recovery: dict | None = None) -> None:
        subtask = current_subtask(state)
        if not subtask.refined_prompt:
            raise RuntimeError(f"Subtask {subtask.seq} has no prompt for video retry")
        base_prompt = self._base_prompt(subtask)
        subtask.video_prompt_base = base_prompt
        subtask.video_retry_attempts += 1
        subtask.recovery_history.append(recovery or {})
        recovery = recovery or {}
        instructions = []
        overall_fix = str(recovery.get("overall_fix", "")).strip()
        if overall_fix:
            instructions.append(overall_fix)
        for issue in recovery.get("issues", []):
            if isinstance(issue, dict) and str(issue.get("fix", "")).strip():
                instructions.append(str(issue["fix"]).strip())
        instructions.extend(
            str(item).strip()
            for item in recovery.get("instructions", [])
            if str(item).strip()
        )
        instructions = list(dict.fromkeys(instructions))
        if instructions:
            constraints = "\n".join(f"- {item}" for item in instructions)
            subtask.refined_prompt = (
                f"{base_prompt.rstrip()}{self.RETRY_MARKER}\n{constraints}"
            )
        else:
            subtask.refined_prompt = base_prompt
        duration_delta = int(recovery.get("duration_delta_seconds", 0))
        if duration_delta:
            current_duration = parse_suggested_duration(
                subtask.refined_prompt,
                int(self.context.config["video"]["default_duration_seconds"]),
            )
            max_duration = int(self.context.config["video"].get("max_duration_seconds", 30))
            subtask.refined_prompt = set_suggested_duration(
                subtask.refined_prompt,
                min(max_duration, current_duration + duration_delta),
            )
        retry_path = (
            self.context.run_dir
            / "tasks"
            / f"task_{subtask.seq:03d}"
            / f"retry_constraints_{subtask.video_attempts + 1:03d}.txt"
        )
        retry_path.parent.mkdir(parents=True, exist_ok=True)
        retry_path.write_text(subtask.refined_prompt, encoding="utf-8")
        subtask.prompt_path = str(retry_path)
        subtask.video_path = None
        subtask.end_frame = None
        subtask.evaluation = {}
        subtask.status = "prompt_ready"
        state.runtime.status = "prompt_ready"
        refresh_execution_state(state)

    @classmethod
    def _base_prompt(cls, subtask: SubtaskState) -> str:
        if subtask.video_prompt_base:
            return subtask.video_prompt_base
        if subtask.repaired_prompt:
            return subtask.repaired_prompt
        return (subtask.refined_prompt or "").split(cls.RETRY_MARKER, 1)[0].rstrip()
