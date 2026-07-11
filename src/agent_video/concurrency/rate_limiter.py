from __future__ import annotations

import threading
import time
from collections import deque


class SlidingWindowRateLimiter:
    def __init__(self, requests_per_window: int = 0, window_seconds: float = 60.0) -> None:
        self.requests_per_window = max(0, int(requests_per_window))
        self.window_seconds = float(window_seconds)
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        if self.requests_per_window <= 0:
            return

        while True:
            sleep_seconds = 0.0
            with self._lock:
                now = time.monotonic()
                self._evict_expired(now)
                if len(self._timestamps) < self.requests_per_window:
                    self._timestamps.append(now)
                    return
                earliest = self._timestamps[0]
                sleep_seconds = max(0.0, self.window_seconds - (now - earliest))

            if sleep_seconds > 0:
                time.sleep(sleep_seconds)

    def _evict_expired(self, now: float) -> None:
        while self._timestamps and (now - self._timestamps[0]) >= self.window_seconds:
            self._timestamps.popleft()
