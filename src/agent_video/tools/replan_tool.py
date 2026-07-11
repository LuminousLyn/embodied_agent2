from __future__ import annotations

import json

from agent_video.state import WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import current_start_frame, current_subtask, refresh_execution_state
from agent_video.tools.planner_tool import PlannerTool


class ReplanTool:
    def __init__(self, context: ToolContext) -> None:
        self.context = context
        self.planner_tool = PlannerTool(context)

    def run(self, state: WorkflowState, reason: str, recovery: dict | None = None) -> None:
        recovery = recovery or {}
        mode = str(recovery.get("mode") or "replan")
        state.runtime.replan_count += 1
        done = [item for item in state.subtasks if item.status == "done"]
        current = current_subtask(state)
        current_position = state.subtasks.index(current)
        remaining_after_current = state.subtasks[current_position + 1 :]
        source_frame = current_start_frame(state)
        if mode == "split_subtask":
            suffix = (
                f"只拆分当前失败任务 seq={current.seq}：{current.raw}。"
                "将它拆成多个可在单段视频中稳定完成、且各自具有明确对象状态变化和独立验收结果的语义子任务。"
                "不要规划当前任务之后的其他任务；后续原计划将由系统原样保留。"
                f"评估与拆分要求：{json.dumps(recovery, ensure_ascii=False)}。"
            )
        else:
            suffix = (
                f"从当前输入帧重新规划当前及所有剩余任务。已完成任务 seq={ [item.seq for item in done] }。"
                f"当前失败任务 seq={current.seq}，失败原因：{reason}。"
                "新规划只包含尚未完成的当前及后续任务。"
                f"必须落实的综合改进建议：{json.dumps(recovery, ensure_ascii=False)}。"
            )
        self.planner_tool.run(state, image_path=source_frame, instruction_suffix=suffix)
        planned = state.subtasks
        if planned:
            planned[0].recovery_history.append(recovery)
        state.subtasks = done + planned + (remaining_after_current if mode == "split_subtask" else [])
        for seq, item in enumerate(state.subtasks, start=1):
            item.seq = seq
            item.raw["seq"] = seq
        for item in done:
            item.status = "done"
        state.planning.subtasks = [item.raw for item in state.subtasks]
        state.current_index = len(done)
        state.runtime.status = "replanned"
        refresh_execution_state(state)
