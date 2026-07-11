from __future__ import annotations

import subprocess
from pathlib import Path


class StitchService:
    def __init__(self, ffmpeg_path: str) -> None:
        self.ffmpeg_path = ffmpeg_path

    def stitch(self, video_paths: list[Path], output_path: Path) -> Path:
        if not video_paths:
            raise ValueError("No videos to stitch")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        list_file = output_path.parent / "concat_list.txt"
        lines = [f"file '{path.resolve().as_posix()}'" for path in video_paths]
        list_file.write_text("\n".join(lines), encoding="utf-8")

        command = [
            self.ffmpeg_path,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c",
            "copy",
            str(output_path),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=300)
            return output_path
        finally:
            if list_file.exists():
                list_file.unlink()
