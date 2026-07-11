"""Decision-tree construction: 把 action_history 回放成「子任务泳道 + attempt 时间线」。

核心回放规则（依据 decision_engine.py / continue_tool.py / replan_tool.py 实测）：
- 维护一个 current_index 指针（0 基）。绝大多数动作都归属于 seq = current_index + 1 的泳道。
- Continue 归属当前泳道，然后 current_index += 1（推进外层循环）。
- Replan 不改变 current_index（replan 把 current_index 设为 len(done)==已 Continue 次数，指针不动），
  作为当前泳道内的一个“边界节点”，携带新旧子任务序列 diff。
- Plan 归属规划元泳道（seq=0）。StitchVideo / Finish 归属收尾元泳道。
- attempt 计数：每遇到一次 GenerateVideo，泳道内 video 计数 +1；Gen/Frame/Validate 展示当前计数，
  Refine/Retry* 展示其正在准备的下一个 attempt。

若 action_history 缺失（老 run / 尚未落盘），回退为：仅根据 state.subtasks 生成线性泳道。
所有产物路径由 ArtifactPaths 基于物理 run_dir 重新推导，绝不信任 state.json 内嵌的过期绝对路径。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .paths import ArtifactPaths, ObserveRoot, PathResolver
from .projection import ProjectedState, load_state

PLAN_LANE_SEQ = 0
FINISH_LANE_SEQ = -1

# 动作 -> 展示用中文短名
ACTION_LABELS = {
    "Plan": "规划",
    "RefinePrompt": "精修Prompt",
    "GenerateVideo": "生成视频",
    "ExtractFrame": "抽取尾帧",
    "Validate": "评估",
    "Continue": "推进",
    "RetryVideo": "重试(视频)",
    "RetryPrompt": "重试(修Prompt)",
    "Replan": "重规划",
    "StitchVideo": "拼接",
    "Finish": "完成",
    "Abort": "中止",
}

# 需要在泳道内“开启一个新 attempt”的动作
NEW_ATTEMPT_ACTIONS = {"RefinePrompt", "RetryPrompt", "RetryVideo"}


@dataclass
class TreeNode:
    id: str
    step: int | None
    action: str
    subtask_seq: int
    attempt: int
    ordinal: int          # 该 action 在本泳道内的出现序号（1 基）
    label: str
    reason: str
    has_payload: bool
    payload_summary: dict[str, Any] = field(default_factory=dict)
    is_loopback: bool = False   # 是否是回环（重试）节点

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "step": self.step,
            "action": self.action,
            "subtask_seq": self.subtask_seq,
            "attempt": self.attempt,
            "ordinal": self.ordinal,
            "label": self.label,
            "reason": self.reason,
            "has_payload": self.has_payload,
            "payload_summary": self.payload_summary,
            "is_loopback": self.is_loopback,
        }


def _payload_summary(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    """从动作 payload 里抽取给节点角标/摘要用的关键信息（兼容空 payload）。"""
    if not isinstance(payload, dict) or not payload:
        return {}
    summary: dict[str, Any] = {}
    for key in ("source", "suggested_action", "selected_action", "mode",
                "budget_used", "budget_limit"):
        if key in payload and payload[key] is not None:
            summary[key] = payload[key]
    if isinstance(payload.get("failure_types"), list) and payload["failure_types"]:
        summary["failure_types"] = payload["failure_types"]
    return summary


def _subtask_lane_meta(subtask: dict[str, Any]) -> dict[str, Any]:
    evaluation = subtask.get("evaluation") or {}
    return {
        "seq": subtask.get("seq"),
        "goal": subtask.get("goal", ""),
        "status": subtask.get("status", "pending"),
        "attempts": subtask.get("attempts", 0),
        "prompt_attempts": subtask.get("prompt_attempts", 0),
        "repair_attempts": subtask.get("repair_attempts", 0),
        "video_attempts": subtask.get("video_attempts", 0),
        "video_retry_attempts": subtask.get("video_retry_attempts", 0),
        "passed": evaluation.get("passed"),
        "score": evaluation.get("score"),
        "suggested_action": evaluation.get("suggested_action"),
        "error": subtask.get("error"),
    }


def build_tree(resolver: PathResolver, root: ObserveRoot, task_id: str) -> dict[str, Any]:
    projected: ProjectedState = load_state(resolver, root, task_id)
    data = projected.data
    if not data:
        return {
            "task_id": task_id,
            "ok": False,
            "error": projected.error,
            "lanes": [],
            "status_bar": {},
            "meta": {"source": projected.source, "fell_back": projected.fell_back},
        }

    subtasks: list[dict[str, Any]] = data.get("subtasks", [])
    runtime: dict[str, Any] = data.get("runtime", {})
    action_history: list[dict[str, Any]] = runtime.get("action_history", [])

    lane_meta_by_seq = {int(s.get("seq")): _subtask_lane_meta(s) for s in subtasks if s.get("seq")}

    if action_history:
        lanes = _replay(action_history, lane_meta_by_seq)
    else:
        lanes = _linear_from_subtasks(subtasks)

    status_bar = _status_bar(data, runtime, subtasks)
    return {
        "task_id": task_id,
        "ok": True,
        "error": None,
        "instruction": data.get("instruction", ""),
        "status": data.get("status", "unknown"),
        "lanes": lanes,
        "status_bar": status_bar,
        "meta": {
            "source": projected.source,
            "fell_back": projected.fell_back,
            "note": projected.error,
        },
    }


def _replay(
    action_history: list[dict[str, Any]],
    lane_meta_by_seq: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    current_index = 0
    plan_version = 0
    # seq -> {"nodes": [...], "video_count": int, "action_counts": {action: n}}
    lane_state: dict[int, dict[str, Any]] = {}

    def lane(seq: int) -> dict[str, Any]:
        if seq not in lane_state:
            lane_state[seq] = {"nodes": [], "video_count": 0, "action_counts": {}}
        return lane_state[seq]

    order: list[int] = []  # 泳道出现顺序

    for entry in action_history:
        action = str(entry.get("action", ""))
        step = entry.get("step")
        reason = str(entry.get("reason", ""))
        payload = entry.get("payload") or {}

        if action == "Plan":
            plan_version += 1
            seq = PLAN_LANE_SEQ
        elif action in {"StitchVideo", "Finish"}:
            seq = FINISH_LANE_SEQ
        else:
            seq = current_index + 1

        if seq not in order:
            order.append(seq)
        lane_obj = lane(seq)
        counts = lane_obj["action_counts"]
        counts[action] = counts.get(action, 0) + 1
        ordinal = counts[action]

        if action == "GenerateVideo":
            lane_obj["video_count"] += 1
        video_count = lane_obj["video_count"]
        attempt = video_count if video_count > 0 else 1
        if action in NEW_ATTEMPT_ACTIONS:
            attempt = video_count + 1

        if action == "Replan":
            plan_version += 1

        node = TreeNode(
            id=f"s{step}",
            step=step,
            action=action,
            subtask_seq=seq,
            attempt=attempt,
            ordinal=ordinal,
            label=ACTION_LABELS.get(action, action),
            reason=reason,
            has_payload=bool(payload),
            payload_summary=_payload_summary(action, payload),
            is_loopback=action in {"RetryVideo", "RetryPrompt"},
        )
        lane_obj["nodes"].append(node.to_dict())

        if action == "Continue":
            current_index += 1

    return _assemble_lanes(order, lane_state, lane_meta_by_seq)


def _assemble_lanes(
    order: list[int],
    lane_state: dict[int, dict[str, Any]],
    lane_meta_by_seq: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    # 泳道排序：Plan(0) 最前，Finish(-1) 最后，中间按 seq 升序
    def sort_key(seq: int) -> tuple[int, int]:
        if seq == PLAN_LANE_SEQ:
            return (0, 0)
        if seq == FINISH_LANE_SEQ:
            return (2, 0)
        return (1, seq)

    lanes: list[dict[str, Any]] = []
    for seq in sorted(lane_state.keys(), key=sort_key):
        obj = lane_state[seq]
        if seq == PLAN_LANE_SEQ:
            lane = {"seq": seq, "kind": "plan", "title": "规划", "meta": {}, "nodes": obj["nodes"]}
        elif seq == FINISH_LANE_SEQ:
            lane = {"seq": seq, "kind": "finish", "title": "收尾", "meta": {}, "nodes": obj["nodes"]}
        else:
            meta = lane_meta_by_seq.get(seq, {"seq": seq, "goal": "", "status": "pending"})
            lane = {
                "seq": seq,
                "kind": "subtask",
                "title": f"ST{seq}",
                "meta": meta,
                "nodes": obj["nodes"],
            }
        lanes.append(lane)
    return lanes


def _linear_from_subtasks(subtasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """无 action_history 时的兜底：按最终子任务状态生成线性泳道。"""
    lanes: list[dict[str, Any]] = []
    for subtask in subtasks:
        seq = int(subtask.get("seq", len(lanes) + 1))
        meta = _subtask_lane_meta(subtask)
        nodes: list[dict[str, Any]] = []
        synthetic = []
        if subtask.get("refined_prompt") or subtask.get("prompt_path"):
            synthetic.append("RefinePrompt")
        if subtask.get("video_path"):
            synthetic.append("GenerateVideo")
        if subtask.get("end_frame"):
            synthetic.append("ExtractFrame")
        if subtask.get("evaluation"):
            synthetic.append("Validate")
        if subtask.get("status") == "done":
            synthetic.append("Continue")
        for i, action in enumerate(synthetic, start=1):
            nodes.append(
                TreeNode(
                    id=f"st{seq}_n{i}",
                    step=None,
                    action=action,
                    subtask_seq=seq,
                    attempt=max(1, subtask.get("video_attempts", 1)),
                    ordinal=1,
                    label=ACTION_LABELS.get(action, action),
                    reason="(reconstructed from final state)",
                    has_payload=False,
                ).to_dict()
            )
        lanes.append({"seq": seq, "kind": "subtask", "title": f"ST{seq}", "meta": meta, "nodes": nodes})
    return lanes


def _status_bar(
    data: dict[str, Any],
    runtime: dict[str, Any],
    subtasks: list[dict[str, Any]],
) -> dict[str, Any]:
    current_index = data.get("current_index", 0)
    current_seq = current_index + 1 if current_index < len(subtasks) else None
    current = subtasks[current_index] if 0 <= current_index < len(subtasks) else None
    return {
        "status": data.get("status", "unknown"),
        "runtime_status": runtime.get("status"),
        "current_subtask_seq": current_seq,
        "current_attempt": current.get("video_attempts") if current else None,
        "last_action": runtime.get("last_action"),
        "last_decision": runtime.get("last_decision"),
        "cost": runtime.get("cost", {}),
        "running_time_seconds": runtime.get("running_time_seconds"),
        "checkpoint_index": runtime.get("checkpoint_index"),
        "retry_count": runtime.get("retry_count"),
        "replan_count": runtime.get("replan_count"),
        "subtask_count": len(subtasks),
        "done_count": sum(1 for s in subtasks if s.get("status") == "done"),
    }
