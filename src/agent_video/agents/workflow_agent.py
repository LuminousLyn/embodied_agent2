from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any

from agent_video.agents.actions import Action, ActionType
from agent_video.agents.decision_engine import DecisionEngine
from agent_video.concurrency import get_global_resource_manager
from agent_video.models.seed_pro_client import SeedProClient
from agent_video.models.seedance_client import SeedanceClient
from agent_video.services.evaluation_service import EvaluationService
from agent_video.services.frame_service import FrameService
from agent_video.services.planner_service import PlannerService
from agent_video.services.prompt_refiner_service import PromptRefinerService
from agent_video.services.repair_service import RepairService
from agent_video.services.scene_memory_service import SceneMemoryService
from agent_video.services.stitch_service import StitchService
from agent_video.services.validation_service import ValidationService
from agent_video.services.video_service import VideoService
from agent_video.state import WorkflowState, state_path
from agent_video.tools.checkpoint_tool import CheckpointTool
from agent_video.tools.context import ToolContext
from agent_video.tools.continue_tool import ContinueTool
from agent_video.tools.extract_frame_tool import ExtractFrameTool
from agent_video.tools.generate_video_tool import GenerateVideoTool
from agent_video.tools.helpers import current_subtask, refresh_execution_state
from agent_video.tools.planner_tool import PlannerTool
from agent_video.tools.refine_prompt_tool import RefinePromptTool
from agent_video.tools.replan_tool import ReplanTool
from agent_video.tools.retry_prompt_tool import RetryPromptTool
from agent_video.tools.retry_video_tool import RetryVideoTool
from agent_video.tools.stitch_video_tool import StitchVideoTool
from agent_video.tools.validation_tool import ValidationTool
from agent_video.utils.file_utils import copy_input_image, ensure_dir
from agent_video.utils.json_utils import read_json, write_json


class WorkflowAgent:
    def __init__(self, config: dict[str, Any], project_root: Path, logger: logging.Logger) -> None:
        self.config = config
        self.project_root = project_root
        self.logger = logger
        self.dry_run = bool(config["project"].get("dry_run", True))
        self.decision_engine = DecisionEngine(config)
        resource_manager = get_global_resource_manager(config=config, logger=logger)

        prompt_dir = Path(config["paths"]["prompt_dir"])
        seed_pro = SeedProClient(
            config["models"]["seed_pro"],
            dry_run=self.dry_run,
            logger=logger,
            resource_manager=resource_manager,
        )
        seedance = SeedanceClient(
            config["models"]["seedance"],
            config["video"],
            dry_run=self.dry_run,
            logger=logger,
            resource_manager=resource_manager,
        )

        self.validation = ValidationService()
        self.services = {
            "planner": PlannerService(seed_pro, prompt_dir, config["prompts"]["planning"], logger),
            "refiner": PromptRefinerService(seed_pro, prompt_dir, config["prompts"]["refine"]),
            "evaluator": EvaluationService(
                seed_pro,
                prompt_dir,
                config["prompts"]["evaluate_frame"],
                config["agent"],
            ),
            "repairer": RepairService(seed_pro, prompt_dir, config["prompts"]["repair"]),
            "video": VideoService(seedance, config["video"]["ffmpeg_path"], self.dry_run, logger),
            "frame": FrameService(
                config["video"]["ffmpeg_path"],
                config["video"].get("ffprobe_path"),
            ),
            "stitcher": StitchService(config["video"]["ffmpeg_path"]),
            "memory_service": SceneMemoryService(),
        }

    def run(self, image_path: Path, instruction: str, task_id: str | None = None) -> Path:
        start_time = time.time()
        image_path = image_path.resolve()
        self.validation.validate_input_image(image_path)
        task_id = task_id or self._task_id_from_image(image_path)

        output_root = ensure_dir(Path(self.config["paths"]["output_dir"]))
        run_dir = ensure_dir(output_root / task_id)
        state_file = state_path(output_root, task_id)

        if self.config["agent"].get("resume", True) and state_file.exists():
            state = WorkflowState.from_dict(read_json(state_file))
            refresh_execution_state(state)
            self.logger.info("resume_state=%s", state_file)
        else:
            initial_frame = copy_input_image(image_path, run_dir / "frames" / "step_000_initial.jpg")
            state = WorkflowState(task_id=task_id, instruction=instruction, initial_frame=str(initial_frame))
            state.execution.current_frame = str(initial_frame)

        context = self._build_tool_context(run_dir)
        checkpoint = CheckpointTool(output_root)
        tools = self._build_tools(context)
        checkpoint.save(state, start_time=start_time)

        max_steps = int(self.config["agent"].get("max_agent_steps", 100))
        for _ in range(max_steps):
            action = self.decision_engine.decide(state)
            self._record_action(state, action)
            self.logger.info("decision action=%s reason=%s", action.type, action.reason)
            try:
                final_path = self._dispatch_action(action, state, tools)
                checkpoint.save(state, start_time=start_time)
                if final_path:
                    return final_path
            except Exception as exc:
                self._record_error(state, exc)
                checkpoint.save(state, start_time=start_time)
                if action.type == ActionType.ABORT:
                    raise

        state.status = "failed"
        state.runtime.status = "failed"
        state.runtime.error = f"Agent exceeded max_agent_steps={max_steps}"
        checkpoint.save(state, start_time=start_time)
        raise RuntimeError(state.runtime.error)

    def _build_tool_context(self, run_dir: Path) -> ToolContext:
        return ToolContext(
            config=self.config,
            run_dir=run_dir,
            logger=self.logger,
            dry_run=self.dry_run,
            planner=self.services["planner"],
            refiner=self.services["refiner"],
            video=self.services["video"],
            frame=self.services["frame"],
            evaluator=self.services["evaluator"],
            repairer=self.services["repairer"],
            stitcher=self.services["stitcher"],
            validation=self.validation,
            memory_service=self.services["memory_service"],
        )

    @staticmethod
    def _build_tools(context: ToolContext) -> dict[ActionType, Any]:
        return {
            ActionType.PLAN: PlannerTool(context),
            ActionType.REFINE_PROMPT: RefinePromptTool(context),
            ActionType.GENERATE_VIDEO: GenerateVideoTool(context),
            ActionType.EXTRACT_FRAME: ExtractFrameTool(context),
            ActionType.VALIDATE: ValidationTool(context),
            ActionType.CONTINUE: ContinueTool(context),
            ActionType.RETRY_VIDEO: RetryVideoTool(context),
            ActionType.RETRY_PROMPT: RetryPromptTool(context),
            ActionType.REPLAN: ReplanTool(context),
            ActionType.STITCH_VIDEO: StitchVideoTool(context),
        }

    def _dispatch_action(
        self,
        action: Action,
        state: WorkflowState,
        tools: dict[ActionType, Any],
    ) -> Path | None:
        if action.type == ActionType.FINISH:
            return Path(state.final_video_path) if state.final_video_path else None
        if action.type == ActionType.ABORT:
            state.status = "aborted"
            state.runtime.status = "aborted"
            state.runtime.error = action.reason
            raise RuntimeError(action.reason)
        if action.type == ActionType.REPLAN:
            tools[action.type].run(state, reason=action.reason, recovery=action.payload)
            return None
        if action.type in {ActionType.RETRY_PROMPT, ActionType.RETRY_VIDEO}:
            tools[action.type].run(state, recovery=action.payload)
            return None
        result = tools[action.type].run(state)
        if action.type == ActionType.PLAN:
            self.validation.validate_plan(state)
        if action.type == ActionType.STITCH_VIDEO:
            return result
        return None

    @staticmethod
    def _record_action(state: WorkflowState, action: Action) -> None:
        state.runtime.last_action = action.type.value
        state.runtime.last_decision = action.reason
        state.runtime.action_history.append(
            {
                "step": len(state.runtime.action_history) + 1,
                "action": action.type.value,
                "reason": action.reason,
                "payload": action.payload,
            }
        )

    def _record_error(self, state: WorkflowState, exc: Exception) -> None:
        message = str(exc)
        state.runtime.error = message
        state.errors.append(message)
        self.logger.exception("agent_action_failed")
        try:
            subtask = current_subtask(state)
            subtask.error = message
            subtask.status = "error"
        except Exception:
            state.status = "failed"
            state.runtime.status = "failed"

    @staticmethod
    def _task_id_from_image(image_path: Path) -> str:
        stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", image_path.stem).strip("_")
        return stem or "task"
