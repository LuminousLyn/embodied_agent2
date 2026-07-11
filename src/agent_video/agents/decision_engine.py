from __future__ import annotations

from typing import Any

from agent_video.agents.actions import Action, ActionType
from agent_video.services.evaluation_schema import SCORE_KEYS, normalize_evaluation
from agent_video.state import SubtaskState, WorkflowState


class DecisionEngine:
    """Pure decision layer: inspect WorkflowState and return the next Action."""

    def __init__(self, config: dict[str, Any]) -> None:
        agent_config = config["agent"]
        self.agent_config = agent_config
        self.max_video_retries = int(agent_config.get("max_video_retries", agent_config.get("max_attempts_per_subtask", 2)))
        self.max_prompt_repairs = int(agent_config.get("max_prompt_repairs", 1))
        self.max_replans = int(agent_config.get("max_replans", 1))
        self.enable_visual_evaluation = bool(agent_config.get("enable_visual_evaluation", True))
        self.enable_prompt_repair = bool(agent_config.get("enable_prompt_repair", True))

    def decide(self, state: WorkflowState) -> Action:
        if state.status in {"failed", "aborted"}:
            return Action(ActionType.ABORT, "workflow already failed or aborted")
        if state.final_video_path:
            return Action(ActionType.FINISH, "final video already exists")
        if not state.subtasks:
            return Action(ActionType.PLAN, "planning is missing")

        current = self._current_subtask(state)
        if current is None:
            return Action(ActionType.STITCH_VIDEO, "all subtasks are done")

        if current.status == "pending":
            return Action(ActionType.REFINE_PROMPT, "current task has no refined prompt")
        if current.status == "prompt_ready":
            return Action(ActionType.GENERATE_VIDEO, "prompt is ready, video is missing")
        if current.status == "video_ready":
            return Action(ActionType.EXTRACT_FRAME, "video exists, tail frame is missing")
        if current.status == "frame_ready":
            if self.enable_visual_evaluation:
                return Action(ActionType.VALIDATE, "tail frame is ready for visual validation")
            return Action(ActionType.CONTINUE, "visual validation is disabled")
        if current.status == "validation_ready":
            return self._decide_after_validation(state, current)
        if current.status == "error":
            return self._decide_after_error(state, current)
        if current.status == "done":
            return Action(ActionType.CONTINUE, "current task is already done")

        return Action(ActionType.ABORT, f"unknown subtask status: {current.status}")

    def _decide_after_validation(self, state: WorkflowState, current: SubtaskState) -> Action:
        evaluation = current.evaluation or {}
        if "llm_decision_valid" not in evaluation:
            evaluation = normalize_evaluation(evaluation, self.agent_config)
            current.evaluation = evaluation
            if current.validation_history:
                current.validation_history[-1] = evaluation
            else:
                current.validation_history.append(evaluation)
        if evaluation.get("passed", False):
            return Action(ActionType.CONTINUE, "validation passed")

        failures = self._failure_types(evaluation)
        suggested = str(evaluation.get("suggested_action", "")).lower()
        if evaluation.get("llm_decision_valid", False):
            if suggested == "continue":
                return self._fallback_action(
                    state,
                    current,
                    evaluation,
                    failures,
                    suggested,
                    extra_error="VLM suggested continue but code gate failed",
                )
            direct = self._action_from_vlm(state, current, evaluation, failures, suggested)
            return direct
        return self._fallback_action(state, current, evaluation, failures, suggested)

    def _action_from_vlm(
        self,
        state: WorkflowState,
        current: SubtaskState,
        evaluation: dict[str, Any],
        failures: list[str],
        suggested: str,
    ) -> Action:
        payload = self._recovery_payload(evaluation, failures, "vlm", suggested)
        overall_fix = payload["overall_fix"]
        if suggested == "retry_video":
            if self._can_retry_video(current):
                return Action(ActionType.RETRY_VIDEO, f"VLM suggested retry_video: {overall_fix}", payload)
            return self._budget_abort("vlm", suggested, current.video_retry_attempts, self.max_video_retries)
        if suggested == "repair_prompt":
            if not self.enable_prompt_repair:
                return self._disabled_abort("vlm", suggested)
            if current.repair_attempts < self.max_prompt_repairs:
                return Action(ActionType.RETRY_PROMPT, f"VLM suggested repair_prompt: {overall_fix}", payload)
            return self._budget_abort("vlm", suggested, current.repair_attempts, self.max_prompt_repairs)
        if suggested in {"split_subtask", "replan"}:
            if state.runtime.replan_count < self.max_replans:
                payload["mode"] = suggested
                return Action(ActionType.REPLAN, f"VLM suggested {suggested}: {overall_fix}", payload)
            return self._budget_abort("vlm", suggested, state.runtime.replan_count, self.max_replans)
        return self._fallback_action(
            state,
            current,
            evaluation,
            failures,
            suggested,
            extra_error=f"unsupported VLM action: {suggested}",
        )

    def _fallback_action(
        self,
        state: WorkflowState,
        current: SubtaskState,
        evaluation: dict[str, Any],
        failures: list[str],
        requested_action: str,
        extra_error: str | None = None,
    ) -> Action:
        instructions, duration_delta = self._fallback_instructions(evaluation, failures)
        reason = self._failure_summary(evaluation, failures)
        errors = list(evaluation.get("normalization_errors", []))
        if extra_error:
            errors.append(extra_error)
        selected = self._rule_action_for_failures(failures)
        prefix = f"VLM protocol fallback selected {selected} ({requested_action or 'missing'}; errors={errors}); {reason}"
        payload = self._recovery_payload(evaluation, failures, "rule_fallback", selected)
        payload.update({
            "requested_action": requested_action,
            "fallback_reason": errors,
            "instructions": instructions,
            "duration_delta_seconds": duration_delta,
        })

        if selected == "repair_prompt":
            if not self.enable_prompt_repair:
                return self._disabled_abort("rule_fallback", selected)
            if current.repair_attempts >= self.max_prompt_repairs:
                return self._budget_abort("rule_fallback", selected, current.repair_attempts, self.max_prompt_repairs)
            return Action(ActionType.RETRY_PROMPT, prefix, payload)
        if selected == "retry_video":
            if not self._can_retry_video(current):
                return self._budget_abort("rule_fallback", selected, current.video_retry_attempts, self.max_video_retries)
            return Action(ActionType.RETRY_VIDEO, prefix, payload)
        if selected == "replan":
            if state.runtime.replan_count >= self.max_replans:
                return self._budget_abort("rule_fallback", selected, state.runtime.replan_count, self.max_replans)
            payload["mode"] = "replan"
            return Action(ActionType.REPLAN, prefix, payload)
        return Action(ActionType.ABORT, f"rule fallback selected unsupported action={selected}; {reason}")

    @staticmethod
    def _failure_types(evaluation: dict[str, Any]) -> list[str]:
        value = evaluation.get("failure_types", evaluation.get("failure_type", "other"))
        if isinstance(value, str):
            values = value.replace("/", ",").split(",")
        elif isinstance(value, list):
            values = value
        else:
            values = ["other"]
        result = [
            str(item).strip()
            for item in values
            if str(item).strip() not in {"", "none"}
        ]
        return result or ["other"]

    @staticmethod
    def _failure_summary(evaluation: dict[str, Any], failures: list[str]) -> str:
        scores = ", ".join(
            f"{name}={float(evaluation.get(name, 0.0)):.2f}"
            for name in SCORE_KEYS
        )
        return f"failures={','.join(failures)}; {scores}"

    def _can_retry_video(self, current: SubtaskState) -> bool:
        return current.video_retry_attempts < self.max_video_retries

    @staticmethod
    def _rule_action_for_failures(failures: list[str]) -> str:
        failure_set = set(failures) or {"other"}
        if failure_set & {"robot_deform", "hallucination", "tail_not_usable"}:
            return "retry_video"
        if failure_set & {"action_incomplete", "object_missing", "object_drift", "camera_shift", "motion_unstable"}:
            return "repair_prompt"
        return "replan"

    @staticmethod
    def _budget_abort(source: str, action: str, used: int, limit: int) -> Action:
        return Action(
            ActionType.ABORT,
            f"{source} selected {action} but budget exhausted: used={used}, limit={limit}",
            {
                "source": source,
                "selected_action": action,
                "budget_used": used,
                "budget_limit": limit,
            },
        )

    @staticmethod
    def _disabled_abort(source: str, action: str) -> Action:
        return Action(
            ActionType.ABORT,
            f"{source} selected {action} but the action is disabled",
            {
                "source": source,
                "selected_action": action,
                "disabled": True,
            },
        )

    @staticmethod
    def _recovery_payload(
        evaluation: dict[str, Any],
        failures: list[str],
        source: str,
        suggested_action: str,
    ) -> dict[str, Any]:
        return {
            "source": source,
            "suggested_action": suggested_action,
            "overall_fix": str(evaluation.get("overall_fix", "")).strip(),
            "failure_types": failures,
            "failed_dimensions": evaluation.get("failed_dimensions", []),
            "issues": evaluation.get("issues", []),
            "scores": {key: evaluation.get(key) for key in SCORE_KEYS},
            "mode": None,
        }

    @staticmethod
    def _fallback_instructions(
        evaluation: dict[str, Any], failures: list[str]
    ) -> tuple[list[str], int]:
        instructions: list[str] = []
        duration_delta = 0
        failure_set = set(failures)
        if "action_incomplete" in failure_set:
            duration_delta = 2
            instructions.append("延长动作执行时间，前80%完成核心动作，最后20%保持目标终态稳定")
        if failure_set & {"object_missing", "object_drift", "identity_change"}:
            instructions.append("逐项锁定物体身份、数量、颜色和位置，禁止新增、消失、替换或穿模")
        if "robot_deform" in failure_set:
            instructions.append("锁定机械臂数量、外观和夹爪拓扑，仅允许任务指定关节运动")
        if "hallucination" in failure_set:
            instructions.append("禁止生成人手、额外物体、额外机械结构或场景中不存在的内容")
        if failure_set & {"camera_shift", "motion_unstable"}:
            instructions.append("固定相机并降低运动幅度和速度，保持连续轨迹，禁止跳变和画面漂移")
        if "tail_not_usable" in failure_set:
            instructions.append("动作结束后静止一秒，生成清晰且可直接续接的稳定尾帧")
        for issue in evaluation.get("issues", []):
            if isinstance(issue, dict) and issue.get("fix"):
                instructions.append(str(issue["fix"]))
        return list(dict.fromkeys(instructions)), duration_delta

    def _decide_after_error(self, state: WorkflowState, current: SubtaskState) -> Action:
        error = current.error or state.runtime.error or "unknown error"
        if current.video_path and not current.end_frame:
            return Action(ActionType.EXTRACT_FRAME, f"recover by extracting frame after error: {error}")
        if current.refined_prompt and self._can_retry_video(current):
            return Action(ActionType.RETRY_VIDEO, f"recover by retrying video: {error}")
        if (
            self.enable_prompt_repair
            and current.repair_attempts < self.max_prompt_repairs
        ):
            return Action(ActionType.RETRY_PROMPT, f"recover by repairing prompt: {error}")
        if state.runtime.replan_count < self.max_replans:
            return Action(ActionType.REPLAN, f"recover by replanning: {error}")
        return Action(ActionType.ABORT, f"error recovery budget exhausted: {error}")

    @staticmethod
    def _current_subtask(state: WorkflowState) -> SubtaskState | None:
        for index, subtask in enumerate(state.subtasks):
            if subtask.status != "done":
                state.current_index = index
                return subtask
        return None
