from __future__ import annotations

import base64
import json
import logging
import time
from pathlib import Path
from typing import Any

import requests

from agent_video.concurrency import ApiResourceManager
from agent_video.concurrency.retry import compute_backoff_seconds, parse_retry_after_seconds
from agent_video.env import require_env


class SeedProClient:
    RESOURCE_NAME = "seed_pro_chat"

    def __init__(
        self,
        config: dict[str, Any],
        dry_run: bool,
        logger: logging.Logger,
        resource_manager: ApiResourceManager,
    ) -> None:
        self.config = config
        self.dry_run = dry_run
        self.logger = logger
        self.resource_manager = resource_manager
        self.api_key = "" if dry_run else require_env(config["api_key_env"])

    def generate_with_image(self, image_path: Path, prompt: str) -> str:
        return self.generate_with_images([image_path], prompt)

    def generate_with_images(self, image_paths: list[Path], prompt: str) -> str:
        if self.dry_run:
            return self._dry_response(prompt)
        if not image_paths:
            raise ValueError("At least one image is required")
        messages = [
            {
                "role": "user",
                "content": [{"type": "text", "text": prompt}] + [
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/jpeg;base64,"
                            + base64.b64encode(path.read_bytes()).decode("utf-8")
                        },
                    }
                    for path in image_paths
                ],
            }
        ]
        return self._call_chat(messages)

    def generate_with_video(self, video_path: Path, prompt: str, fps: float = 1.0) -> str:
        if self.dry_run:
            return self._dry_response(prompt)
        if not video_path.exists():
            raise FileNotFoundError(f"Video input not found: {video_path}")
        fps = float(fps)
        if not 0.2 <= fps <= 5.0:
            raise ValueError(f"Video understanding fps must be within [0.2, 5.0], got {fps}")
        mime_type = {
            ".avi": "video/x-msvideo",
            ".mov": "video/quicktime",
        }.get(video_path.suffix.lower(), "video/mp4")
        video_base64 = base64.b64encode(video_path.read_bytes()).decode("utf-8")
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "video_url",
                        "video_url": {
                            "url": f"data:{mime_type};base64,{video_base64}",
                            "fps": fps,
                        },
                    },
                ],
            }
        ]
        return self._call_chat(messages)

    def generate_text(self, prompt: str) -> str:
        if self.dry_run:
            return self._dry_response(prompt)
        return self._call_chat([{"role": "user", "content": prompt}])

    def _call_chat(self, messages: list[dict[str, Any]]) -> str:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.config["model"],
            "messages": messages,
            "temperature": self.config.get("temperature", 0.4),
            "max_tokens": self.config.get("max_tokens", 4096),
        }

        retries = self.config.get("max_retries", 3)
        base_delay = self.config.get(
            "retry_base_delay_seconds",
            self.resource_manager.retry_config().get("base_delay_seconds", 2),
        )
        max_delay = self.config.get(
            "retry_max_delay_seconds",
            self.resource_manager.retry_config().get("max_delay_seconds", 60),
        )
        jitter = self.config.get(
            "retry_jitter_seconds",
            self.resource_manager.retry_config().get("jitter_seconds", 0.5),
        )
        session = self.resource_manager.get_session()
        for attempt in range(retries):
            try:
                with self.resource_manager.acquire(self.RESOURCE_NAME):
                    response = session.post(
                        self.config["api_base"],
                        headers=headers,
                        json=payload,
                        timeout=self.config.get("timeout_seconds", 120),
                    )
                if response.status_code == 429:
                    delay = compute_backoff_seconds(
                        attempt=attempt,
                        base_delay_seconds=base_delay,
                        max_delay_seconds=max_delay,
                        jitter_seconds=jitter,
                        retry_after_seconds=parse_retry_after_seconds(response.headers.get("Retry-After")),
                    )
                    self.resource_manager.record_retry(
                        self.RESOURCE_NAME,
                        delay_seconds=delay,
                        http_429=True,
                    )
                    self.logger.warning("SeedPro hit 429, backoff %.2fs before retry", delay)
                    time.sleep(delay)
                    continue
                self._raise_for_status(response)
                result = response.json()
                return result["choices"][0]["message"]["content"]
            except Exception as exc:
                if attempt == retries - 1:
                    raise RuntimeError(f"SeedPro request failed: {exc}") from exc
                self.logger.warning("SeedPro retry %s/%s: %s", attempt + 1, retries, exc)
                delay = compute_backoff_seconds(
                    attempt=attempt,
                    base_delay_seconds=base_delay,
                    max_delay_seconds=max_delay,
                    jitter_seconds=jitter,
                )
                self.resource_manager.record_retry(
                    self.RESOURCE_NAME,
                    delay_seconds=delay,
                    http_429=False,
                )
                time.sleep(delay)

        raise RuntimeError("SeedPro request failed without exception")

    @staticmethod
    def _raise_for_status(response: requests.Response) -> None:
        if response.status_code < 400:
            return
        body = response.text[:1000]
        raise RuntimeError(
            f"SeedPro HTTP {response.status_code} for {response.url}. Response body: {body}"
        )

    @staticmethod
    def _dry_response(prompt: str) -> str:
        lowered = prompt.lower()
        if "视觉评估" in prompt or "evaluate" in lowered:
            return json.dumps(
                {
                    "action_score": 0.8,
                    "object_score": 0.8,
                    "camera_score": 0.8,
                    "motion_score": 0.8,
                    "consistency_score": 0.8,
                    "tail_score": 0.8,
                    "robot_score": 0.8,
                    "hallucination_free_score": 0.8,
                    "failure_types": [],
                    "issues": [],
                    "overall_fix": "当前片段无需修复",
                    "suggested_action": "continue",
                    "scene_memory_update": {"notes": ["dry_run evaluation passed"]},
                },
                ensure_ascii=False,
            )
        if "修复" in prompt or "repair" in lowered:
            return "固定镜头下，机械臂数量和夹爪形态始终一致，动作更慢、更短、更清晰地完成当前子任务，结束时保持稳定尾帧。\n---\n建议时长: 5秒\n---\n简短描述: dry_run 修复后的子任务动作。"
        if "细化" in prompt or "refine" in lowered:
            return "固定镜头下，机械臂从当前首帧状态开始，稳定、连续、低速地完成当前子任务。画面中的机械臂数量始终保持不变，夹爪保持两指夹爪形态，不出现人手、多余手指或结构变形。操作物体身份保持一致，不漂移、不消失，背景和相机视角保持稳定。动作结束后机械臂和物体停留一秒，形成清晰、可继续下一段生成的尾帧。\n---\n建议时长: 5秒\n---\n简短描述: dry_run 子任务动作。"
        return json.dumps(
            {
                "task_goal": "dry_run demo task",
                "scene_summary": "dry_run scene",
                "scene_type": "fixed",
                "camera": {"view": "fixed front view", "motion": "static"},
                "robot": {"arm_count": 1, "description": "single robot arm"},
                "objects": [],
                "subjects": [{"id": "robot_arm", "name": "robot arm", "state": "visible"}],
                "subtask_sequence": [
                    {
                        "seq": 1,
                        "goal": "perform the first stable manipulation step",
                        "action_type": "demo",
                        "operation_object_id": "",
                        "start_state_hint": "start from input frame",
                        "end_state_intent": "scene remains stable",
                        "constraints": ["keep robot arm count unchanged"],
                        "failure_risks": [],
                    }
                ],
            },
            ensure_ascii=False,
        )
