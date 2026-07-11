from __future__ import annotations

from pathlib import Path

from agent_video.state import SubtaskState, WorkflowState
from agent_video.utils.prompt_format import parse_suggested_duration


def current_subtask(state: WorkflowState) -> SubtaskState:
    if not state.subtasks:
        raise RuntimeError("No subtasks in WorkflowState")
    for index, subtask in enumerate(state.subtasks):
        if subtask.status != "done":
            state.current_index = index
            return subtask
    raise RuntimeError("No unfinished subtask")


def current_start_frame(state: WorkflowState) -> Path:
    index = state.current_index
    if index == 0:
        return Path(state.initial_frame)
    previous = state.subtasks[index - 1]
    if not previous.end_frame:
        raise RuntimeError(f"Previous subtask {previous.seq} has no end frame")
    return Path(previous.end_frame)


def extract_duration(prompt: str, default: int) -> int:
    return parse_suggested_duration(prompt, default)


def refresh_execution_state(state: WorkflowState) -> None:
    unfinished = [item for item in state.subtasks if item.status != "done"]
    current = unfinished[0] if unfinished else None
    state.execution.current_task = current.raw if current else None
    state.execution.current_prompt = current.refined_prompt if current else None
    state.execution.current_video = current.video_path if current else None
    state.execution.current_frame = current.end_frame or current.start_frame if current else None
    state.execution.finished_task = [item.seq for item in state.subtasks if item.status == "done"]
    state.execution.remaining_task = [item.seq for item in state.subtasks if item.status != "done"]
