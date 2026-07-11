from __future__ import annotations

import re


SUGGESTED_DURATION_PATTERN = re.compile(
    r"(?m)^建议时长\s*[:：]\s*(\d+)\s*秒?\s*$"
)


def normalize_suggested_duration(prompt: str) -> str:
    return SUGGESTED_DURATION_PATTERN.sub(
        lambda match: f"建议时长: {int(match.group(1))}秒",
        prompt.strip(),
    )


def parse_suggested_duration(prompt: str, default: int) -> int:
    normalized = normalize_suggested_duration(prompt)
    match = re.search(r"(?m)^建议时长\s*[:：]\s*(\d+)\s*秒\s*$", normalized)
    if not match:
        return default
    return max(1, min(30, int(match.group(1))))


def set_suggested_duration(prompt: str, duration: int) -> str:
    normalized = normalize_suggested_duration(prompt)
    replacement = f"建议时长: {max(1, min(30, int(duration)))}秒"
    if SUGGESTED_DURATION_PATTERN.search(normalized):
        return SUGGESTED_DURATION_PATTERN.sub(replacement, normalized)
    return f"{normalized.rstrip()}\n---\n{replacement}"
