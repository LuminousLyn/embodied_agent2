from __future__ import annotations

import random
from typing import Any


def parse_retry_after_seconds(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, seconds)


def compute_backoff_seconds(
    attempt: int,
    base_delay_seconds: float,
    max_delay_seconds: float,
    jitter_seconds: float = 0.0,
    retry_after_seconds: float | None = None,
) -> float:
    delay = retry_after_seconds if retry_after_seconds is not None else base_delay_seconds * (2 ** attempt)
    delay = min(float(max_delay_seconds), max(float(base_delay_seconds), float(delay)))
    if jitter_seconds > 0:
        delay += random.uniform(0.0, float(jitter_seconds))
    return delay
