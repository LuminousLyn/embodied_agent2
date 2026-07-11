from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ActionType(str, Enum):
    PLAN = "Plan"
    REFINE_PROMPT = "RefinePrompt"
    GENERATE_VIDEO = "GenerateVideo"
    EXTRACT_FRAME = "ExtractFrame"
    VALIDATE = "Validate"
    CONTINUE = "Continue"
    RETRY_VIDEO = "RetryVideo"
    RETRY_PROMPT = "RetryPrompt"
    REPLAN = "Replan"
    STITCH_VIDEO = "StitchVideo"
    FINISH = "Finish"
    ABORT = "Abort"

    def __str__(self) -> str:
        return self.value


@dataclass
class Action:
    type: ActionType
    reason: str
    payload: dict[str, Any] = field(default_factory=dict)
