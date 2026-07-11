from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from agent_video.models.seedance_client import SeedanceClient


class VideoService:
    def __init__(self, client: SeedanceClient, ffmpeg_path: str, dry_run: bool, logger: logging.Logger) -> None:
        self.client = client
        self.ffmpeg_path = ffmpeg_path
        self.dry_run = dry_run
        self.logger = logger

    def generate(
        self,
        image_path: Path,
        prompt: str,
        video_path: Path,
        tail_frame_path: Path,
        duration: int,
    ) -> tuple[Path, Path | None]:
        video_path.parent.mkdir(parents=True, exist_ok=True)
        tail_frame_path.parent.mkdir(parents=True, exist_ok=True)

        if self.dry_run:
            self._make_dry_video(image_path, video_path, duration)
            shutil.copy2(image_path, tail_frame_path)
            return video_path, tail_frame_path

        result = self.client.generate_video(image_path=image_path, prompt=prompt, duration=duration)
        video_url = result.get("video_url")
        last_frame_url = result.get("last_frame_url")
        if not video_url:
            raise RuntimeError("Seedance response missing video_url")
        self.client.download(video_url, video_path)
        if last_frame_url:
            self.client.download(last_frame_url, tail_frame_path)
            return video_path, tail_frame_path
        return video_path, None

    def _make_dry_video(self, image_path: Path, video_path: Path, duration: int) -> None:
        command = [
            self.ffmpeg_path,
            "-y",
            "-loop",
            "1",
            "-i",
            str(image_path),
            "-t",
            str(duration),
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-pix_fmt",
            "yuv420p",
            str(video_path),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=120)
        except Exception as exc:
            self.logger.warning("dry_run ffmpeg failed, writing placeholder: %s", exc)
            video_path.write_text(
                f"dry_run video placeholder for {image_path}\nInstall ffmpeg to create mock mp4.\n",
                encoding="utf-8",
            )
