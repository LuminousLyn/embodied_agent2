from __future__ import annotations

import base64
import logging
import time
from pathlib import Path
from typing import Any

import requests

from agent_video.concurrency import ApiResourceManager
from agent_video.concurrency.retry import compute_backoff_seconds, parse_retry_after_seconds
from agent_video.env import require_env


class SeedanceClient:
    SUBMIT_RESOURCE = "seedance_submit"
    POLL_RESOURCE = "seedance_poll"
    DOWNLOAD_RESOURCE = "video_download"

    def __init__(
        self,
        model_config: dict[str, Any],
        video_config: dict[str, Any],
        dry_run: bool,
        logger: logging.Logger,
        resource_manager: ApiResourceManager,
    ) -> None:
        self.model_config = model_config
        self.video_config = video_config
        self.dry_run = dry_run
        self.logger = logger
        self.resource_manager = resource_manager
        self.api_key = "" if dry_run else require_env(model_config["api_key_env"])

    def generate_video(self, image_path: Path, prompt: str, duration: int | None = None) -> dict[str, str | None]:
        if self.dry_run:
            return {"video_url": None, "last_frame_url": None, "task_id": "dry_run"}

        image_base64 = base64.b64encode(image_path.read_bytes()).decode("utf-8")
        payload = {
            "model": self.model_config["model"],
            "content": [
                {"type": "text", "text": prompt},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"},
                    "role": self.video_config.get("image_role", "first_frame"),
                },
            ],
            "generate_audio": self.video_config.get("generate_audio", False),
            "ratio": self.video_config.get("ratio", "16:9"),
            "resolution": self.video_config.get("resolution", "720p"),
            "duration": duration or self.video_config.get("default_duration_seconds", 5),
            "watermark": False,
            "return_last_frame": self.video_config.get("return_last_frame", True),
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        task_id = self._submit(payload, headers)
        result = self._poll(task_id, headers)
        result["task_id"] = task_id
        return result

    def download(self, url: str, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        session = self.resource_manager.get_session()
        with self.resource_manager.acquire(self.DOWNLOAD_RESOURCE):
            response = session.get(url, stream=True, timeout=self.model_config.get("timeout_seconds", 120))
        response.raise_for_status()
        with output_path.open("wb") as file:
            for chunk in response.iter_content(chunk_size=8192):
                file.write(chunk)
        return output_path

    def _submit(self, payload: dict[str, Any], headers: dict[str, str]) -> str:
        retries = self.model_config.get("max_retries", 3)
        base_delay = self.model_config.get(
            "retry_base_delay_seconds",
            self.resource_manager.retry_config().get("base_delay_seconds", 5),
        )
        max_delay = self.model_config.get(
            "retry_max_delay_seconds",
            self.resource_manager.retry_config().get("max_delay_seconds", 60),
        )
        jitter = self.model_config.get(
            "retry_jitter_seconds",
            self.resource_manager.retry_config().get("jitter_seconds", 0.5),
        )
        session = self.resource_manager.get_session()
        for attempt in range(retries):
            try:
                with self.resource_manager.acquire(self.SUBMIT_RESOURCE):
                    response = session.post(
                        self.model_config["submit_url"],
                        headers=headers,
                        json=payload,
                        timeout=self.model_config.get("timeout_seconds", 120),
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
                        self.SUBMIT_RESOURCE,
                        delay_seconds=delay,
                        http_429=True,
                    )
                    self.logger.warning("Seedance submit hit 429, backoff %.2fs before retry", delay)
                    time.sleep(delay)
                    continue
                self._raise_for_status(response, "Seedance submit")
                task_id = response.json().get("id")
                if not task_id:
                    raise RuntimeError(f"Seedance response missing task id: {response.text}")
                return task_id
            except Exception as exc:
                if attempt == retries - 1:
                    raise RuntimeError(f"Seedance submit failed: {exc}") from exc
                self.logger.warning("Seedance submit retry %s/%s: %s", attempt + 1, retries, exc)
                delay = compute_backoff_seconds(
                    attempt=attempt,
                    base_delay_seconds=base_delay,
                    max_delay_seconds=max_delay,
                    jitter_seconds=jitter,
                )
                self.resource_manager.record_retry(
                    self.SUBMIT_RESOURCE,
                    delay_seconds=delay,
                    http_429=False,
                )
                time.sleep(delay)
        raise RuntimeError("Seedance submit failed without exception")

    def _poll(self, task_id: str, headers: dict[str, str]) -> dict[str, str | None]:
        query_url = f"{self.model_config['query_url'].rstrip('/')}/{task_id}"
        session = self.resource_manager.get_session()
        retries = self.model_config.get("max_retries", 3)
        base_delay = self.model_config.get(
            "retry_base_delay_seconds",
            self.resource_manager.retry_config().get("base_delay_seconds", 5),
        )
        max_delay = self.model_config.get(
            "retry_max_delay_seconds",
            self.resource_manager.retry_config().get("max_delay_seconds", 60),
        )
        jitter = self.model_config.get(
            "retry_jitter_seconds",
            self.resource_manager.retry_config().get("jitter_seconds", 0.5),
        )

        for poll_attempt in range(self.model_config.get("max_poll_attempts", 120)):
            response = None
            for retry_attempt in range(retries):
                try:
                    with self.resource_manager.acquire(self.POLL_RESOURCE):
                        response = session.get(
                            query_url,
                            headers=headers,
                            timeout=self.model_config.get("timeout_seconds", 120),
                        )
                    if response.status_code == 429:
                        delay = compute_backoff_seconds(
                            attempt=retry_attempt,
                            base_delay_seconds=base_delay,
                            max_delay_seconds=max_delay,
                            jitter_seconds=jitter,
                            retry_after_seconds=parse_retry_after_seconds(response.headers.get("Retry-After")),
                        )
                        self.resource_manager.record_retry(
                            self.POLL_RESOURCE,
                            delay_seconds=delay,
                            http_429=True,
                        )
                        self.logger.warning("Seedance poll hit 429, backoff %.2fs before retry", delay)
                        time.sleep(delay)
                        continue
                    self._raise_for_status(response, "Seedance poll")
                    break
                except Exception as exc:
                    if retry_attempt == retries - 1:
                        raise RuntimeError(f"Seedance poll failed: {exc}") from exc
                    self.logger.warning(
                        "Seedance poll retry %s/%s for task %s: %s",
                        retry_attempt + 1,
                        retries,
                        task_id,
                        exc,
                    )
                    delay = compute_backoff_seconds(
                        attempt=retry_attempt,
                        base_delay_seconds=base_delay,
                        max_delay_seconds=max_delay,
                        jitter_seconds=jitter,
                    )
                    self.resource_manager.record_retry(
                        self.POLL_RESOURCE,
                        delay_seconds=delay,
                        http_429=False,
                    )
                    time.sleep(delay)

            if response is None:
                continue
            result = response.json()
            status = result.get("status")
            if status == "succeeded":
                content = result.get("content", {})
                return {
                    "video_url": content.get("video_url"),
                    "last_frame_url": content.get("last_frame_url"),
                }
            if status == "failed":
                raise RuntimeError(f"Seedance task failed: {result}")
            if poll_attempt < self.model_config.get("max_poll_attempts", 120) - 1:
                time.sleep(self.model_config.get("poll_interval_seconds", 5))
        raise TimeoutError(f"Seedance task polling timeout: {task_id}")

    @staticmethod
    def _raise_for_status(response: requests.Response, stage: str) -> None:
        if response.status_code < 400:
            return
        body = response.text[:1000]
        raise RuntimeError(
            f"{stage} HTTP {response.status_code} for {response.url}. Response body: {body}"
        )
