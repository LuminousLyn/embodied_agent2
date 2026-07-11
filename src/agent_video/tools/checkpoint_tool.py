from __future__ import annotations

import time
from pathlib import Path

from agent_video.state import WorkflowState, state_path
from agent_video.utils.json_utils import write_json


class CheckpointTool:
    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir

    def save(self, state: WorkflowState, start_time: float | None = None) -> Path:
        state.runtime.checkpoint_index += 1
        if start_time is not None:
            state.runtime.running_time_seconds = round(time.time() - start_time, 3)
        path = state_path(self.output_dir, state.task_id)
        write_json(path, state.to_dict())
        checkpoint_dir = self.output_dir / state.task_id / "checkpoints"
        checkpoint_path = checkpoint_dir / f"checkpoint_{state.runtime.checkpoint_index:04d}.json"
        write_json(checkpoint_path, state.to_dict())
        return path
