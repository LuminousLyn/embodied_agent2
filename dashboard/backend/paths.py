"""Path resolution, observe-root discovery, and artifact path templates.

设计要点（来自对主项目产物的实测）：
1. state.json 内嵌的绝对路径可能是**过期路径**（不同机器/盘符），因此严禁直接信任；
   所有产物路径都必须由本模块基于「物理 run 目录 + 命名模板」重新推导。
2. 观测根不写死清单，通过 include_globs 在 data_dir 下自动发现含 state.json 的 run 容器目录。
3. 所有对外暴露的文件访问都必须先经过 is_within() 白名单校验，防止路径穿越。

命名模板均来自 src/agent_video/tools/*.py，是产物落盘的权威依据。
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from pathlib import Path
from typing import Any

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


@dataclass(frozen=True)
class ObserveRoot:
    """一个观测根：data 目录下形如 output / output_testX 的容器目录。"""

    key: str          # 唯一标识（相对 data_dir 的目录名）
    label: str        # 展示名
    path: Path        # 绝对路径


class PathResolver:
    """把 dashboard 配置转成可用的路径与观测根发现能力。"""

    def __init__(self, config: dict[str, Any]) -> None:
        self.project_root = Path(config["_project_root"]).resolve()
        observe = config.get("observe", {})
        self.data_dir = (self.project_root / observe.get("data_dir", "data")).resolve()
        self.include_globs: list[str] = list(observe.get("include_globs", ["output", "output_test*"]))
        self.state_filename: str = observe.get("state_filename", "state.json")

        project_paths = config["project"]["paths"]
        self.input_dir = Path(project_paths["input_dir"]).resolve()

    # ---- 观测根发现 -------------------------------------------------------
    def discover_roots(self) -> list[ObserveRoot]:
        """扫描 data_dir 下匹配 include_globs、且至少含一个 */state.json 的子目录。"""
        if not self.data_dir.is_dir():
            return []
        roots: list[ObserveRoot] = []
        for child in sorted(self.data_dir.iterdir()):
            if not child.is_dir():
                continue
            if not any(fnmatch.fnmatch(child.name, pattern) for pattern in self.include_globs):
                continue
            if not self._has_any_run(child):
                continue
            roots.append(ObserveRoot(key=child.name, label=child.name, path=child.resolve()))
        return roots

    def _has_any_run(self, root: Path) -> bool:
        for child in root.iterdir():
            if child.is_dir() and (child / self.state_filename).is_file():
                return True
        return False

    def resolve_root(self, root_key: str) -> ObserveRoot | None:
        for root in self.discover_roots():
            if root.key == root_key:
                return root
        return None

    # ---- run 发现 ---------------------------------------------------------
    def list_runs(self, root: ObserveRoot) -> list[str]:
        """返回该观测根下所有 run（含 state.json 的子目录）的 task_id 列表。"""
        runs: list[str] = []
        for child in sorted(root.path.iterdir()):
            if child.is_dir() and (child / self.state_filename).is_file():
                runs.append(child.name)
        return runs

    def run_dir(self, root: ObserveRoot, task_id: str) -> Path:
        return (root.path / task_id).resolve()

    def state_file(self, root: ObserveRoot, task_id: str) -> Path:
        return self.run_dir(root, task_id) / self.state_filename

    def checkpoints_dir(self, root: ObserveRoot, task_id: str) -> Path:
        return self.run_dir(root, task_id) / "checkpoints"

    # ---- 输入图片 ---------------------------------------------------------
    def list_input_images(self) -> list[Path]:
        if not self.input_dir.is_dir():
            return []
        return sorted(
            path
            for path in self.input_dir.iterdir()
            if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
        )

    @staticmethod
    def task_id_from_image_stem(stem: str) -> str:
        """与 workflow_agent._task_id_from_image 保持一致的清洗规则。"""
        import re

        cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem).strip("_")
        return cleaned or "task"

    # ---- 产物路径模板（权威来源：src/agent_video/tools/*.py）--------------
    def artifacts(self, run_dir: Path) -> "ArtifactPaths":
        return ArtifactPaths(run_dir)

    # ---- 安全校验 ---------------------------------------------------------
    def safe_roots(self) -> list[Path]:
        """允许被文件服务读取的根白名单：所有观测根 + input_dir。"""
        roots = [root.path for root in self.discover_roots()]
        if self.input_dir.is_dir():
            roots.append(self.input_dir)
        return roots

    def is_within_allowed(self, candidate: Path) -> bool:
        try:
            resolved = candidate.resolve()
        except OSError:
            return False
        for base in self.safe_roots():
            try:
                resolved.relative_to(base)
                return True
            except ValueError:
                continue
        return False


class ArtifactPaths:
    """基于物理 run_dir 推导所有产物路径，不依赖 state.json 内嵌路径。"""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir

    # 规划
    def global_plan(self, plan_version: int) -> Path:
        return self.run_dir / "tasks" / f"global_plan_v{plan_version:03d}.json"

    def latest_global_plan(self) -> Path | None:
        tasks_dir = self.run_dir / "tasks"
        if not tasks_dir.is_dir():
            return None
        plans = sorted(tasks_dir.glob("global_plan_v*.json"))
        return plans[-1] if plans else None

    def all_global_plans(self) -> list[Path]:
        tasks_dir = self.run_dir / "tasks"
        if not tasks_dir.is_dir():
            return []
        return sorted(tasks_dir.glob("global_plan_v*.json"))

    # 子任务目录
    def task_dir(self, seq: int) -> Path:
        return self.run_dir / "tasks" / f"task_{seq:03d}"

    def prompt_attempt(self, seq: int, prompt_attempts: int) -> Path:
        return self.task_dir(seq) / f"prompt_attempt_{prompt_attempts:03d}.txt"

    def all_prompt_attempts(self, seq: int) -> list[Path]:
        d = self.task_dir(seq)
        return sorted(d.glob("prompt_attempt_*.txt")) if d.is_dir() else []

    def repair(self, seq: int, repair_attempts: int) -> Path:
        return self.task_dir(seq) / f"repair_{repair_attempts:03d}.txt"

    def all_repairs(self, seq: int) -> list[Path]:
        d = self.task_dir(seq)
        return sorted(d.glob("repair_*.txt")) if d.is_dir() else []

    def retry_constraints(self, seq: int, next_video_attempt: int) -> Path:
        # 注意：命名用 video_attempts+1（见 retry_video_tool.py）
        return self.task_dir(seq) / f"retry_constraints_{next_video_attempt:03d}.txt"

    def all_retry_constraints(self, seq: int) -> list[Path]:
        d = self.task_dir(seq)
        return sorted(d.glob("retry_constraints_*.txt")) if d.is_dir() else []

    def validation(self, seq: int, video_attempts: int) -> Path:
        return self.task_dir(seq) / f"validation_{video_attempts:03d}.json"

    def all_validations(self, seq: int) -> list[Path]:
        d = self.task_dir(seq)
        return sorted(d.glob("validation_*.json")) if d.is_dir() else []

    # 视频
    def video_dir(self, seq: int) -> Path:
        return self.run_dir / "videos" / f"task_{seq:03d}"

    def video_attempt(self, seq: int, video_attempts: int) -> Path:
        return self.video_dir(seq) / f"task_{seq:03d}_attempt_{video_attempts:03d}.mp4"

    def all_video_attempts(self, seq: int) -> list[Path]:
        d = self.video_dir(seq)
        return sorted(d.glob(f"task_{seq:03d}_attempt_*.mp4")) if d.is_dir() else []

    # 帧
    def initial_frame(self) -> Path:
        return self.run_dir / "frames" / "step_000_initial.jpg"

    def tail_frame_ffmpeg(self, seq: int) -> Path:
        return self.run_dir / "frames" / f"task_{seq:03d}_tail_ffmpeg.jpg"

    def tail_frame_api(self, seq: int) -> Path:
        return self.run_dir / "frames" / f"task_{seq:03d}_tail_api.jpg"

    def start_frame_for(self, seq: int) -> Path:
        # 第 1 段用初始帧，之后用上一段的尾帧
        if seq <= 1:
            return self.initial_frame()
        return self.tail_frame_ffmpeg(seq - 1)

    # 最终产物
    def final_video(self, task_id: str) -> Path:
        return self.run_dir / "final" / f"{task_id}_final.mp4"
