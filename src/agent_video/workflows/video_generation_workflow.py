from __future__ import annotations

from agent_video.agents.actions import ActionType


VIDEO_GENERATION_ACTION_GRAPH: dict[ActionType, list[ActionType]] = {
    ActionType.PLAN: [ActionType.REFINE_PROMPT],
    ActionType.REFINE_PROMPT: [ActionType.GENERATE_VIDEO],
    ActionType.GENERATE_VIDEO: [ActionType.EXTRACT_FRAME],
    ActionType.EXTRACT_FRAME: [ActionType.VALIDATE],
    ActionType.VALIDATE: [
        ActionType.CONTINUE,
        ActionType.RETRY_VIDEO,
        ActionType.RETRY_PROMPT,
        ActionType.REPLAN,
        ActionType.ABORT,
    ],
    ActionType.CONTINUE: [ActionType.REFINE_PROMPT, ActionType.STITCH_VIDEO],
    ActionType.RETRY_VIDEO: [ActionType.GENERATE_VIDEO],
    ActionType.RETRY_PROMPT: [ActionType.GENERATE_VIDEO],
    ActionType.REPLAN: [ActionType.REFINE_PROMPT],
    ActionType.STITCH_VIDEO: [ActionType.FINISH],
    ActionType.FINISH: [],
    ActionType.ABORT: [],
}


def allowed_next_actions(action: ActionType) -> list[ActionType]:
    return VIDEO_GENERATION_ACTION_GRAPH[action]
