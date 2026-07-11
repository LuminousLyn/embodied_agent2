from __future__ import annotations

from agent_video.state import SceneMemory, SubtaskState


class SceneMemoryService:
    @staticmethod
    def apply_evaluation(memory: SceneMemory, subtask: SubtaskState) -> SceneMemory:
        update = subtask.evaluation.get("scene_memory_update", {})
        if not isinstance(update, dict):
            return memory

        notes = update.get("notes", [])
        if isinstance(notes, str):
            notes = [notes]
        for note in notes:
            if note and note not in memory.notes:
                memory.notes.append(note)

        for key in ("objects", "subjects", "robot", "camera"):
            if key in update and update[key]:
                setattr(memory, key, update[key])
        return memory
