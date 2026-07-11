from __future__ import annotations

from typing import Any


SCORE_KEYS = (
    "action_score",
    "object_score",
    "camera_score",
    "motion_score",
    "consistency_score",
    "tail_score",
    "robot_score",
    "hallucination_free_score",
)

FAILURE_TYPES = {
    "action_incomplete",
    "object_missing",
    "object_drift",
    "camera_shift",
    "motion_unstable",
    "identity_change",
    "robot_deform",
    "hallucination",
    "tail_not_usable",
    "other",
}

SUGGESTED_ACTIONS = {
    "continue",
    "repair_prompt",
    "retry_video",
    "split_subtask",
    "replan",
}

SEVERITIES = {"minor", "major", "critical"}

DIMENSION_FAILURE = {
    "action_score": "action_incomplete",
    "object_score": "object_drift",
    "camera_score": "camera_shift",
    "motion_score": "motion_unstable",
    "consistency_score": "identity_change",
    "tail_score": "tail_not_usable",
    "robot_score": "robot_deform",
    "hallucination_free_score": "hallucination",
}


def _coerce_score(value: Any, default: float) -> tuple[float, bool]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default, False
    valid = 0.0 <= number <= 1.0
    return round(max(0.0, min(1.0, number)), 3), valid


def _failure_types(value: list[Any]) -> tuple[list[str], list[str]]:
    result: list[str] = []
    warnings: list[str] = []
    for item in value:
        name = str(item).strip().lower()
        if not name or name == "none":
            continue
        if name not in FAILURE_TYPES:
            name = "other"
            warnings.append(f"unknown failure type: {item}")
        if name not in result:
            result.append(name)
    return result, warnings


def normalize_evaluation(raw: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Normalize a VLM evaluation and compute the deterministic pass gate."""
    if not isinstance(raw, dict):
        raise ValueError("Evaluation response must be a JSON object")

    errors: list[str] = []
    warnings: list[str] = []
    thresholds = config.get("evaluation_thresholds", {})
    default_threshold = float(thresholds.get("default", 0.6))
    scores_obj = raw.get("scores") if isinstance(raw.get("scores"), dict) else {}
    scores: dict[str, float] = {}
    for key in SCORE_KEYS:
        explicit = key in raw or key in scores_obj
        value = raw.get(key, scores_obj.get(key))
        score, valid = _coerce_score(value, default_threshold)
        if not explicit or not valid:
            score = default_threshold
        scores[key] = score
        if not explicit:
            warnings.append(f"missing score: {key}")
        elif not valid:
            warnings.append(f"invalid score: {key}")

    failed_dimensions = [
        key
        for key in SCORE_KEYS
        if scores[key] < float(thresholds.get(key, default_threshold))
    ]

    if "failure_types" not in raw:
        errors.append("missing failure_types")
        failures = []
    elif not isinstance(raw.get("failure_types"), list):
        errors.append("failure_types must be a list")
        failures = []
    else:
        failures, failure_warnings = _failure_types(raw["failure_types"])
        warnings.extend(failure_warnings)
    for key in failed_dimensions:
        failure = DIMENSION_FAILURE[key]
        if failure not in failures:
            failures.append(failure)

    if "issues" not in raw:
        errors.append("missing issues")
        raw_issues = []
    elif not isinstance(raw.get("issues"), list):
        raw_issues = []
        errors.append("issues must be a list")
    else:
        raw_issues = raw["issues"]
    issues: list[dict[str, str]] = []
    for index, item in enumerate(raw_issues):
        if not isinstance(item, dict):
            warnings.append(f"invalid issue at index {index}")
            issues.append(
                {
                    "type": "other",
                    "severity": "major",
                    "evidence": "",
                    "fix": "",
                }
            )
            continue
        issue_type = str(item.get("type", "")).strip().lower()
        severity = str(item.get("severity", "")).strip().lower()
        evidence = str(item.get("evidence", "")).strip()
        fix = str(item.get("fix", "")).strip()
        if issue_type not in FAILURE_TYPES:
            issue_type = "other"
            warnings.append(f"invalid issue type at index {index}")
        if severity not in SEVERITIES:
            severity = "major"
            warnings.append(f"invalid issue severity at index {index}")
        if not evidence:
            warnings.append(f"missing issue evidence at index {index}")
        if not fix:
            warnings.append(f"missing issue fix at index {index}")
        issues.append(
            {
                "type": issue_type,
                "severity": severity,
                "evidence": evidence,
                "fix": fix,
            }
        )

    serious_issues = [
        issue for issue in issues if issue["severity"] in {"major", "critical"}
    ]
    for issue in serious_issues:
        if issue["type"] not in failures:
            failures.append(issue["type"])

    issue_types = {issue["type"] for issue in issues}
    for failure in failures:
        if failure not in issue_types:
            warnings.append(f"failure has no matching issue: {failure}")

    overall_fix = str(raw.get("overall_fix") or raw.get("reason") or "").strip()
    if not str(raw.get("overall_fix", "")).strip():
        errors.append("missing overall_fix")

    suggested_action = str(raw.get("suggested_action", "")).strip().lower()
    if suggested_action not in SUGGESTED_ACTIONS:
        errors.append("invalid suggested_action")

    passed = not failed_dimensions and not serious_issues
    protocol_valid = not errors

    normalized = {
        key: value
        for key, value in raw.items()
        if key not in {"overall_score", "score", "reason", "scores", "passed"}
    }
    normalized.update(scores)
    normalized.update(
        {
            "passed": passed,
            "failure_type": failures[0] if failures else "none",
            "failure_types": failures,
            "failed_dimensions": failed_dimensions,
            "issues": issues,
            "overall_fix": overall_fix,
            "suggested_action": suggested_action,
            "llm_decision_valid": protocol_valid,
            "normalization_errors": errors,
            "normalization_warnings": warnings,
        }
    )
    return normalized
