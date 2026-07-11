from __future__ import annotations

import json
from pathlib import Path

from agent_video.models.seed_pro_client import SeedProClient
from agent_video.services.evaluation_schema import normalize_evaluation
from agent_video.state import SceneMemory, SubtaskState
from agent_video.utils.file_utils import read_text_template
from agent_video.utils.json_utils import extract_json_object, write_json


class EvaluationService:
    def __init__(self, client: SeedProClient, prompt_dir: Path, template_name: str, agent_config: dict) -> None:
        self.client = client
        self.prompt_path = prompt_dir / template_name
        self.agent_config = agent_config

    def evaluate(
        self,
        video_path: Path,
        scene_memory: SceneMemory,
        subtask: SubtaskState,
        output_path: Path,
    ) -> dict:
        template = read_text_template(self.prompt_path)
        prompt = template.format(
            scene_memory=json.dumps(scene_memory.__dict__, ensure_ascii=False, indent=2),
            subtask=json.dumps(subtask.raw, ensure_ascii=False, indent=2),
            refined_prompt=subtask.refined_prompt or "",
        )
        video_fps = float(self.agent_config.get("evaluation_video_fps", 1.0))
        raw_text = self.client.generate_with_video(video_path, prompt, fps=video_fps)
        result = normalize_evaluation(extract_json_object(raw_text), self.agent_config)
        write_json(output_path, result)
        return result
