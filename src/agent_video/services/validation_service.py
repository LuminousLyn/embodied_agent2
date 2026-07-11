from __future__ import annotations

from pathlib import Path

from agent_video.state import WorkflowState


class ValidationService:
    @staticmethod
    def validate_input_image(path: Path) -> None:
        if not path.exists():
            raise FileNotFoundError(f"Input image not found: {path}")
        if not path.is_file():
            raise ValueError(f"Input image is not a file: {path}")

    @staticmethod
    def validate_plan(state: WorkflowState) -> None:
        if not state.subtasks:
            raise ValueError("Workflow state has no subtasks")
        seqs = [item.seq for item in state.subtasks]
        if len(seqs) != len(set(seqs)):
            raise ValueError(f"Duplicate subtask seq values: {seqs}")

    @staticmethod
    def validate_step_outputs(video_path: Path, tail_frame_path: Path | None) -> None:
        if not video_path.exists():
            raise FileNotFoundError(f"Video output missing: {video_path}")
        if tail_frame_path is not None and not tail_frame_path.exists():
            raise FileNotFoundError(f"Tail frame output missing: {tail_frame_path}")
