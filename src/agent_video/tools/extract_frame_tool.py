from __future__ import annotations

from pathlib import Path

from agent_video.state import WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import current_subtask, refresh_execution_state


class ExtractFrameTool:
    def __init__(self, context: ToolContext) -> None:
        self.context = context

    def run(self, state: WorkflowState) -> None:
        subtask = current_subtask(state)
        if not subtask.video_path:
            raise RuntimeError(f"Subtask {subtask.seq} has no generated video")

        pending_tail = subtask.raw.get("pending_tail_frame")
        if pending_tail:
            tail_frame = Path(pending_tail)
        else:
            tail_frame = self.context.frame.extract_tail_frame(
                Path(subtask.video_path),
                self.context.run_dir / "frames" / f"task_{subtask.seq:03d}_tail_ffmpeg.jpg",
            )

        self.context.validation.validate_step_outputs(Path(subtask.video_path), tail_frame)
        subtask.end_frame = str(tail_frame)
        subtask.status = "frame_ready"
        state.runtime.status = "frame_ready"
        refresh_execution_state(state)
