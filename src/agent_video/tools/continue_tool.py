from __future__ import annotations

from agent_video.state import WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import current_subtask, refresh_execution_state


class ContinueTool:
    def __init__(self, context: ToolContext) -> None:
        self.context = context

    def run(self, state: WorkflowState) -> None:
        subtask = current_subtask(state)
        if subtask.evaluation:
            state.scene_memory = self.context.memory_service.apply_evaluation(state.scene_memory, subtask)
        subtask.status = "done"
        subtask.error = None
        state.current_index = min(state.current_index + 1, len(state.subtasks))
        state.runtime.status = "executing"
        refresh_execution_state(state)
