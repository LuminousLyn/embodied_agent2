from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_video.services.evaluation_service import EvaluationService
from agent_video.services.frame_service import FrameService
from agent_video.services.planner_service import PlannerService
from agent_video.services.prompt_refiner_service import PromptRefinerService
from agent_video.services.repair_service import RepairService
from agent_video.services.scene_memory_service import SceneMemoryService
from agent_video.services.stitch_service import StitchService
from agent_video.services.validation_service import ValidationService
from agent_video.services.video_service import VideoService


@dataclass
class ToolContext:
    config: dict[str, Any]
    run_dir: Path
    logger: logging.Logger
    dry_run: bool
    planner: PlannerService
    refiner: PromptRefinerService
    video: VideoService
    frame: FrameService
    evaluator: EvaluationService
    repairer: RepairService
    stitcher: StitchService
    validation: ValidationService
    memory_service: SceneMemoryService
