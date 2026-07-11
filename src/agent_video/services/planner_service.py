from __future__ import annotations

import logging
from pathlib import Path

from agent_video.models.seed_pro_client import SeedProClient
from agent_video.state import SceneMemory, SubtaskState
from agent_video.utils.file_utils import read_text_template
from agent_video.utils.json_utils import extract_json_object, write_json


class PlannerService:
    def __init__(
        self,
        client: SeedProClient,
        prompt_dir: Path,
        template_name: str,
        logger: logging.Logger,
    ) -> None:
        self.client = client
        self.prompt_path = prompt_dir / template_name
        self.logger = logger

    def run(
        self,
        image_path: Path,
        instruction: str,
        output_path: Path,
        max_subtasks: int,
    ) -> tuple[SceneMemory, list[SubtaskState]]:
        template = read_text_template(self.prompt_path)
        prompt = template.format(instruction=instruction, max_subtasks=max_subtasks)
        raw_text = self.client.generate_with_image(image_path, prompt)
        plan = extract_json_object(raw_text)
        write_json(output_path, plan)

        memory = SceneMemory(
            objects=plan.get("objects", []),
            subjects=plan.get("subjects", []),
            robot=plan.get("robot", {}),
            camera=plan.get("camera", {}),
            notes=[plan.get("scene_summary", ""), f"scene_type={plan.get('scene_type', 'unknown')}"],
        )

        subtasks = []
        for index, item in enumerate(plan.get("subtask_sequence", [])[:max_subtasks], start=1):
            seq = int(item.get("seq", index))
            semantic_task = str(item.get("semantic_task", "")).strip()
            goal = semantic_task or item.get("goal") or item.get("task_goal") or item.get("end_state_intent") or f"subtask {seq}"
            item["semantic_task"] = goal
            end_state = str(item.get("end_state_intent", goal)).strip()
            criteria = item.get("success_criteria")
            if not isinstance(criteria, list) or not criteria:
                item["success_criteria"] = [end_state]
            try:
                duration = int(item.get("estimated_duration_seconds", 5))
            except (TypeError, ValueError):
                duration = 5
            item["estimated_duration_seconds"] = max(4, min(10, duration))
            subtasks.append(SubtaskState(seq=seq, goal=goal, raw=item))

        if not subtasks:
            raise ValueError("Planner returned empty subtask_sequence")
        return memory, subtasks
