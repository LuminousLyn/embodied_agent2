from __future__ import annotations

import logging
import threading
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any, Iterator

from agent_video.concurrency.rate_limiter import SlidingWindowRateLimiter
from agent_video.concurrency.runtime_metrics import RuntimeMetricsWriter
from agent_video.concurrency.session import get_shared_session

DEFAULT_RESOURCE_CONFIG = {
    "max_inflight": 0,
    "requests_per_minute": 0,
}

_RESOURCE_MANAGER: "ApiResourceManager | None" = None
_RESOURCE_MANAGER_LOCK = threading.Lock()


class ApiResource:
    def __init__(self, name: str, config: dict[str, Any], metrics_writer: RuntimeMetricsWriter | None = None) -> None:
        merged = dict(DEFAULT_RESOURCE_CONFIG)
        merged.update(config or {})
        self.name = name
        self.metrics_writer = metrics_writer
        max_inflight = int(merged.get("max_inflight", 0) or 0)
        rpm = int(merged.get("requests_per_minute", 0) or 0)
        self._semaphore = threading.BoundedSemaphore(max_inflight) if max_inflight > 0 else None
        self._rate_limiter = SlidingWindowRateLimiter(rpm) if rpm > 0 else None

    @contextmanager
    def acquire(self) -> Iterator[None]:
        if self._rate_limiter is not None:
            self._rate_limiter.acquire()

        semaphore_context = self._semaphore if self._semaphore is not None else nullcontext()
        with semaphore_context:
            if self.metrics_writer is not None:
                self.metrics_writer.record_request_started(self.name)
            try:
                yield
            finally:
                if self.metrics_writer is not None:
                    self.metrics_writer.record_request_finished(self.name)


class ApiResourceManager:
    def __init__(self, config: dict[str, Any], logger: logging.Logger | None = None) -> None:
        self.logger = logger or logging.getLogger("agent_video")
        concurrency = config.get("concurrency", {})
        self.session_settings = dict(concurrency.get("session", {}))
        self.retry_settings = dict(concurrency.get("retry", {}))
        resources = concurrency.get("resources", {})
        metrics_path = concurrency.get("runtime_metrics_file")
        if metrics_path:
            output_path = Path(metrics_path)
        else:
            output_root = Path(config.get("paths", {}).get("output_dir", "."))
            output_path = output_root / "_runtime" / "runtime_metrics.json"
        self.metrics_writer = RuntimeMetricsWriter(
            output_path=output_path,
            max_cases=int(concurrency.get("max_cases", 1) or 1),
            session_settings=self.session_settings,
            resource_configs=resources,
            logger=self.logger,
        )
        self._resources = {
            str(name): ApiResource(str(name), resource_config, metrics_writer=self.metrics_writer)
            for name, resource_config in resources.items()
        }
        self._resource_lock = threading.Lock()

    def get_session(self):
        return get_shared_session(self.session_settings)

    def retry_config(self) -> dict[str, Any]:
        return dict(self.retry_settings)

    def resource(self, name: str) -> ApiResource:
        with self._resource_lock:
            resource = self._resources.get(name)
            if resource is None:
                resource = ApiResource(name, {}, metrics_writer=self.metrics_writer)
                self._resources[name] = resource
            return resource

    @contextmanager
    def acquire(self, name: str) -> Iterator[None]:
        with self.resource(name).acquire():
            yield

    def set_batch(self, total_cases: int) -> None:
        self.metrics_writer.set_batch(total_cases)

    def mark_case_started(self) -> None:
        self.metrics_writer.mark_case_started()

    def mark_case_finished(self, failed: bool) -> None:
        self.metrics_writer.mark_case_finished(failed=failed)

    def record_retry(self, resource_name: str, delay_seconds: float, http_429: bool) -> None:
        self.metrics_writer.record_retry(
            resource_name=resource_name,
            delay_seconds=delay_seconds,
            http_429=http_429,
        )


def get_global_resource_manager(
    config: dict[str, Any] | None = None,
    logger: logging.Logger | None = None,
) -> ApiResourceManager:
    global _RESOURCE_MANAGER

    if _RESOURCE_MANAGER is None:
        with _RESOURCE_MANAGER_LOCK:
            if _RESOURCE_MANAGER is None:
                _RESOURCE_MANAGER = ApiResourceManager(config or {}, logger=logger)
    return _RESOURCE_MANAGER
