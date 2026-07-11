from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any


class RuntimeMetricsWriter:
    def __init__(
        self,
        output_path: Path,
        max_cases: int,
        session_settings: dict[str, Any],
        resource_configs: dict[str, dict[str, Any]],
        logger: logging.Logger | None = None,
    ) -> None:
        self.output_path = output_path
        self.max_cases = max(1, int(max_cases or 1))
        self.session_settings = dict(session_settings)
        self.resource_configs = {
            str(name): dict(config or {})
            for name, config in (resource_configs or {}).items()
        }
        self.logger = logger or logging.getLogger("agent_video")
        self._lock = threading.Lock()
        self._persist_retry_count = 3
        self._persist_retry_delay_seconds = 0.05
        self._last_persist_warning_at = 0.0
        self._batch_total_cases = 0
        self._active_cases = 0
        self._completed_cases = 0
        self._failed_cases = 0
        self._resources: dict[str, dict[str, Any]] = {
            name: {
                "current_inflight": 0,
                "request_timestamps": [],
                "retry_timestamps": [],
                "retry_delays": [],
                "http_429_timestamps": [],
            }
            for name in self.resource_configs
        }

    def set_batch(self, total_cases: int) -> None:
        with self._lock:
            self._batch_total_cases = max(0, int(total_cases))
            self._persist_locked()

    def mark_case_started(self) -> None:
        with self._lock:
            self._active_cases += 1
            self._persist_locked()

    def mark_case_finished(self, failed: bool) -> None:
        with self._lock:
            self._active_cases = max(0, self._active_cases - 1)
            self._completed_cases += 1
            if failed:
                self._failed_cases += 1
            self._persist_locked()

    def record_request_started(self, resource_name: str) -> None:
        with self._lock:
            resource = self._ensure_resource(resource_name)
            now = time.time()
            resource["current_inflight"] += 1
            resource["request_timestamps"].append(now)
            self._persist_locked(now=now)

    def record_request_finished(self, resource_name: str) -> None:
        with self._lock:
            resource = self._ensure_resource(resource_name)
            resource["current_inflight"] = max(0, resource["current_inflight"] - 1)
            self._persist_locked()

    def record_retry(self, resource_name: str, delay_seconds: float, http_429: bool) -> None:
        with self._lock:
            resource = self._ensure_resource(resource_name)
            now = time.time()
            resource["retry_timestamps"].append(now)
            resource["retry_delays"].append({"timestamp": now, "delay_seconds": float(delay_seconds)})
            if http_429:
                resource["http_429_timestamps"].append(now)
            self._persist_locked(now=now)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._build_snapshot_locked()

    def _ensure_resource(self, resource_name: str) -> dict[str, Any]:
        if resource_name not in self._resources:
            self._resources[resource_name] = {
                "current_inflight": 0,
                "request_timestamps": [],
                "retry_timestamps": [],
                "retry_delays": [],
                "http_429_timestamps": [],
            }
        if resource_name not in self.resource_configs:
            self.resource_configs[resource_name] = {}
        return self._resources[resource_name]

    def _build_snapshot_locked(self) -> dict[str, Any]:
        now = time.time()
        resources = []
        total_http_inflight = 0
        total_recent_429 = 0
        total_recent_requests = 0
        retry_delay_count = 0
        retry_delay_sum = 0.0

        for name in sorted(self.resource_configs):
            metrics = self._ensure_resource(name)
            request_ts = self._prune_recent(metrics["request_timestamps"], now)
            retry_ts = self._prune_recent(metrics["retry_timestamps"], now)
            http_429_ts = self._prune_recent(metrics["http_429_timestamps"], now)
            retry_delays = self._prune_recent_delay_items(metrics["retry_delays"], now)
            avg_retry_delay = (
                sum(item["delay_seconds"] for item in retry_delays) / len(retry_delays)
                if retry_delays else 0.0
            )
            cfg = self.resource_configs.get(name, {})
            current_inflight = int(metrics["current_inflight"])
            total_http_inflight += current_inflight
            total_recent_429 += len(http_429_ts)
            total_recent_requests += len(request_ts)
            retry_delay_count += len(retry_delays)
            retry_delay_sum += sum(item["delay_seconds"] for item in retry_delays)

            resources.append({
                "name": name,
                "max_inflight": int(cfg.get("max_inflight", 0) or 0),
                "requests_per_minute": int(cfg.get("requests_per_minute", 0) or 0),
                "current_inflight": current_inflight,
                "recent_requests_60s": len(request_ts),
                "recent_retries_60s": len(retry_ts),
                "recent_429_60s": len(http_429_ts),
                "avg_retry_delay_seconds_60s": round(avg_retry_delay, 2),
            })

        queued_cases = max(0, self._batch_total_cases - self._active_cases - self._completed_cases)
        avg_retry_delay_total = round(retry_delay_sum / retry_delay_count, 2) if retry_delay_count else 0.0
        return {
            "available": True,
            "generated_at": now,
            "cases": {
                "max_cases": self.max_cases,
                "batch_total_cases": self._batch_total_cases,
                "running_cases": self._active_cases,
                "queued_cases": queued_cases,
                "completed_cases": self._completed_cases,
                "failed_cases": self._failed_cases,
            },
            "session": {
                "pool_connections": int(self.session_settings.get("pool_connections", 0) or 0),
                "pool_maxsize": int(self.session_settings.get("pool_maxsize", 0) or 0),
                "pool_block": bool(self.session_settings.get("pool_block", True)),
                "current_http_inflight": total_http_inflight,
            },
            "summary": {
                "recent_requests_60s": total_recent_requests,
                "recent_429_60s": total_recent_429,
                "avg_retry_delay_seconds_60s": avg_retry_delay_total,
            },
            "resources": resources,
        }

    @staticmethod
    def _prune_recent(values: list[float], now: float) -> list[float]:
        threshold = now - 60.0
        kept = [value for value in values if value >= threshold]
        values[:] = kept
        return kept

    @staticmethod
    def _prune_recent_delay_items(values: list[dict[str, float]], now: float) -> list[dict[str, float]]:
        threshold = now - 60.0
        kept = [value for value in values if value.get("timestamp", 0.0) >= threshold]
        values[:] = kept
        return kept

    def _persist_locked(self, now: float | None = None) -> None:
        snapshot = self._build_snapshot_locked() if now is None else self._build_snapshot_locked()
        try:
            self.output_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = self.output_path.with_suffix(".tmp")
            payload = json.dumps(snapshot, ensure_ascii=False, indent=2)
            for attempt in range(self._persist_retry_count):
                try:
                    temp_path.write_text(payload, encoding="utf-8")
                    temp_path.replace(self.output_path)
                    return
                except PermissionError:
                    if attempt == self._persist_retry_count - 1:
                        raise
                    time.sleep(self._persist_retry_delay_seconds)
        except Exception as exc:
            self._warn_persist_failed(exc)

    def _warn_persist_failed(self, exc: Exception) -> None:
        now = time.time()
        # 节流 warning，避免 dashboard 高频轮询时刷爆日志。
        if now - self._last_persist_warning_at < 5.0:
            return
        self._last_persist_warning_at = now
        self.logger.warning(
            "runtime metrics persist skipped: %s",
            exc,
        )
