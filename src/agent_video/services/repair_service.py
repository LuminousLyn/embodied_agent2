from __future__ import annotations

import json
from pathlib import Path

from agent_video.models.seed_pro_client import SeedProClient
from agent_video.state import SceneMemory, SubtaskState
from agent_video.utils.file_utils import read_text_template
from agent_video.utils.prompt_format import normalize_suggested_duration


class RepairService:
    def __init__(self, client: SeedProClient, prompt_dir: Path, template_name: str) -> None:
        self.client = client
        self.prompt_path = prompt_dir / template_name

    def repair_prompt(
        self,
        image_path: Path,
        scene_memory: SceneMemory,
        subtask: SubtaskState,
        previous_prompt: str,
        output_path: Path,
        recovery: dict | None = None,
    ) -> str:
        template = read_text_template(self.prompt_path)
        prompt = template.format(
            scene_memory=json.dumps(scene_memory.__dict__, ensure_ascii=False, indent=2),
            subtask=json.dumps(subtask.raw, ensure_ascii=False, indent=2),
            previous_prompt=previous_prompt,
            evaluation=json.dumps(subtask.evaluation, ensure_ascii=False, indent=2),
            recovery=json.dumps(recovery or {}, ensure_ascii=False, indent=2),
        )
        repaired = normalize_suggested_duration(self.client.generate_with_image(image_path, prompt))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(repaired, encoding="utf-8")
        return repaired
