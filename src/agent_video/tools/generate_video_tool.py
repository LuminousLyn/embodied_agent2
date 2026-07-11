from __future__ import annotations

from pathlib import Path

from agent_video.state import WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import current_start_frame, current_subtask, extract_duration, refresh_execution_state


class GenerateVideoTool:
    def __init__(self, context: ToolContext) -> None:
        self.context = context

    def run(self, state: WorkflowState) -> None:
        subtask = current_subtask(state)
        if not subtask.refined_prompt:
            raise RuntimeError(f"Subtask {subtask.seq} has no refined prompt")

        start_frame = Path(subtask.start_frame) if subtask.start_frame else current_start_frame(state)
        subtask.video_attempts += 1
        subtask.attempts = subtask.video_attempts
        step_dir = self.context.run_dir / "videos" / f"task_{subtask.seq:03d}"
        video_path = step_dir / f"task_{subtask.seq:03d}_attempt_{subtask.video_attempts:03d}.mp4"
        api_tail = self.context.run_dir / "frames" / f"task_{subtask.seq:03d}_tail_api.jpg"
        duration = extract_duration(
            subtask.refined_prompt,
            default=int(self.context.config["video"]["default_duration_seconds"]),
        )
        min_duration = int(self.context.config["video"].get("min_duration_seconds", 1))
        max_duration = int(self.context.config["video"].get("max_duration_seconds", 30))
        duration = max(min_duration, min(max_duration, duration))
        self.context.logger.info(
            "seedance_request subtask=%s attempt=%s duration=%s",
            subtask.seq,
            subtask.video_attempts,
            duration,
        )

        video_path, tail_frame = self.context.video.generate(
            image_path=start_frame,
            prompt=subtask.refined_prompt,
            video_path=video_path,
            tail_frame_path=api_tail,
            duration=duration,
        )
        subtask.video_path = str(video_path)
        subtask.raw["pending_tail_frame"] = str(tail_frame) if tail_frame else None
        subtask.status = "video_ready"
        if subtask.video_attempts > 1:
            state.runtime.retry_count += 1
        state.runtime.status = "video_ready"
        refresh_execution_state(state)
