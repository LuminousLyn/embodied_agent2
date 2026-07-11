from __future__ import annotations

import json
from pathlib import Path

from agent_video.models.seed_pro_client import SeedProClient
from agent_video.state import SceneMemory, SubtaskState
from agent_video.utils.file_utils import read_text_template
from agent_video.utils.prompt_format import normalize_suggested_duration


class PromptRefinerService:
    def __init__(self, client: SeedProClient, prompt_dir: Path, template_name: str) -> None:
        self.client = client
        self.prompt_path = prompt_dir / template_name

    def run(
        self,
        image_path: Path,
        instruction: str,
        scene_memory: SceneMemory,
        all_subtasks: list[SubtaskState],
        current_subtask: SubtaskState,
        output_path: Path,
    ) -> str:
        template = read_text_template(self.prompt_path)
        prompt = template.format(
            instruction=instruction,
            scene_memory=json.dumps(scene_memory.__dict__, ensure_ascii=False, indent=2),
            all_subtasks=json.dumps([item.raw for item in all_subtasks], ensure_ascii=False, indent=2),
            current_subtask=json.dumps(current_subtask.raw, ensure_ascii=False, indent=2),
        )
        refined = normalize_suggested_duration(self.client.generate_with_image(image_path, prompt))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(refined, encoding="utf-8")
        return refined
