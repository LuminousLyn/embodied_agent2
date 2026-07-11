"""Media helpers: ffprobe video info + 安全文件读取（受路径白名单约束）。

零外部依赖：ffprobe 路径来自主项目 config.video.ffprobe_path。
"""

from __future__ import annotations

import json
import mimetypes
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .paths import PathResolver


@dataclass
class FileResponse:
    ok: bool
    path: Path | None
    content_type: str
    error: str | None = None


def guess_content_type(path: Path) -> str:
    ctype, _ = mimetypes.guess_type(str(path))
    return ctype or "application/octet-stream"


def resolve_safe_file(resolver: PathResolver, raw_path: str) -> FileResponse:
    """把前端传来的绝对/相对路径解析为可安全读取的文件。"""
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = (resolver.project_root / candidate).resolve()
    if not resolver.is_within_allowed(candidate):
        return FileResponse(ok=False, path=None, content_type="", error="path outside allowed roots")
    if not candidate.is_file():
        return FileResponse(ok=False, path=None, content_type="", error="file not found")
    return FileResponse(ok=True, path=candidate, content_type=guess_content_type(candidate))


def video_info(resolver: PathResolver, config: dict[str, Any], raw_path: str) -> dict[str, Any]:
    """用 ffprobe 读取视频时长/分辨率/帧率。ffprobe 不可用时返回 available=False，不报错。"""
    resolved = resolve_safe_file(resolver, raw_path)
    if not resolved.ok or resolved.path is None:
        return {"available": False, "error": resolved.error}

    ffprobe = config["project"]["video"].get("ffprobe_path", "ffprobe")
    cmd = [
        ffprobe,
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,duration",
        "-show_entries", "format=duration",
        "-of", "json",
        str(resolved.path),
    ]
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "error": f"ffprobe unavailable: {exc}"}

    if completed.returncode != 0:
        return {"available": False, "error": completed.stderr.strip()[:200]}

    try:
        probe = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"available": False, "error": "cannot parse ffprobe output"}

    stream = (probe.get("streams") or [{}])[0]
    fmt = probe.get("format") or {}
    duration = _to_float(stream.get("duration")) or _to_float(fmt.get("duration"))
    return {
        "available": True,
        "width": stream.get("width"),
        "height": stream.get("height"),
        "fps": _parse_fraction(stream.get("r_frame_rate")),
        "duration_seconds": round(duration, 2) if duration else None,
        "size_bytes": resolved.path.stat().st_size,
    }


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_fraction(value: Any) -> float | None:
    if not value or "/" not in str(value):
        return _to_float(value)
    num, _, den = str(value).partition("/")
    n, d = _to_float(num), _to_float(den)
    if not n or not d:
        return None
    return round(n / d, 2)
