from __future__ import annotations

import subprocess
from pathlib import Path


class FrameService:
    def __init__(self, ffmpeg_path: str, ffprobe_path: str | None = None) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path or self._derived_ffprobe_path(ffmpeg_path)

    def extract_tail_frame(self, video_path: Path, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        command = [
            self.ffmpeg_path,
            "-y",
            "-sseof",
            "-0.5",
            "-i",
            str(video_path),
            "-update",
            "1",
            "-q:v",
            "2",
            str(output_path),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=120)
        except Exception:
            duration = self._probe_duration(video_path)
            fallback_command = [
                self.ffmpeg_path,
                "-y",
                "-ss",
                f"{max(0.0, duration - 0.05):.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(output_path),
            ]
            subprocess.run(fallback_command, check=True, capture_output=True, text=True, timeout=120)
        return output_path

    def extract_evaluation_frames(
        self,
        video_path: Path,
        output_dir: Path,
        ratios: list[float],
    ) -> list[Path]:
        """Extract chronological samples so evaluation can inspect motion, not only the tail."""
        duration = self._probe_duration(video_path)
        output_dir.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for index, ratio in enumerate(ratios, start=1):
            ratio = max(0.01, min(0.99, float(ratio)))
            output_path = output_dir / f"sample_{index:02d}_{int(ratio * 100):02d}pct.jpg"
            command = [
                self.ffmpeg_path,
                "-y",
                "-ss",
                f"{duration * ratio:.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                str(output_path),
            ]
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=120)
            paths.append(output_path)
        return paths

    def _probe_duration(self, video_path: Path) -> float:
        command = [
            self.ffprobe_path,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ]
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
        duration = float(result.stdout.strip())
        if duration <= 0:
            raise RuntimeError(f"Invalid video duration: {duration}")
        return duration

    @staticmethod
    def _derived_ffprobe_path(ffmpeg_path: str) -> str:
        path = Path(ffmpeg_path)
        if path.name == ffmpeg_path:
            return "ffprobe"
        return str(path.with_name("ffprobe" + path.suffix))
