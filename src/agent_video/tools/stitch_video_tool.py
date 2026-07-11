from __future__ import annotations

from pathlib import Path

from agent_video.state import WorkflowState
from agent_video.tools.context import ToolContext
from agent_video.tools.helpers import refresh_execution_state


class StitchVideoTool:
    def __init__(self, context: ToolContext) -> None:
        self.context = context

    def run(self, state: WorkflowState) -> Path:
        final_path = self.context.run_dir / "final" / f"{state.task_id}_final.mp4"
        videos = [Path(item.video_path) for item in state.subtasks if item.video_path]
        if self.context.dry_run and any(not self._looks_like_video(path) for path in videos):
            final_path.parent.mkdir(parents=True, exist_ok=True)
            final_path.write_text("dry_run final placeholder\n", encoding="utf-8")
        else:
            self.context.stitcher.stitch(videos, final_path)

        state.final_video_path = str(final_path)
        state.status = "done"
        state.runtime.status = "done"
        refresh_execution_state(state)
        return final_path

    @staticmethod
    def _looks_like_video(path: Path) -> bool:
        if not path.exists() or path.stat().st_size < 32:
            return False
        try:
            return b"ftyp" in path.read_bytes()[:32]
        except OSError:
            return False
