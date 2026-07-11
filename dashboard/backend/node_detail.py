"""Node detail: 把被点击的决策树节点解析成右栏友好化详情。

节点定位方式：前端回传 subtask_seq + action + ordinal（该动作在泳道内第几次出现）。
详情内容按 action 类型分派，产物路径全部由 ArtifactPaths 基于物理 run_dir 重新推导，
再包装成 /api/file?path=... 可访问的 URL（供前端 <img>/<video> 直接引用）。

阈值来自主项目 config.agent.evaluation_thresholds，绝不硬编码。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .paths import ArtifactPaths, ObserveRoot, PathResolver
from .projection import load_state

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

SCORE_LABELS = {
    "action_score": "动作完成度",
    "object_score": "物体一致性",
    "camera_score": "相机稳定",
    "motion_score": "运动稳定",
    "consistency_score": "身份一致",
    "tail_score": "尾帧可用",
    "robot_score": "机械臂形态",
    "hallucination_free_score": "无幻觉",
}


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _read_json(path: Path) -> dict[str, Any] | None:
    text = _read_text(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _file_ref(resolver: PathResolver, path: Path) -> dict[str, Any] | None:
    """把物理路径包成前端可用的引用；文件不存在则返回 exists=False。"""
    exists = path.is_file()
    return {
        "path": str(path),
        "name": path.name,
        "exists": exists,
        "url": f"/api/file?path={quote(str(path), safe='')}" if exists else None,
    }


def _split_prompt_blocks(prompt: str) -> dict[str, str]:
    """refine prompt 用 '---' 分隔为：正文 / 建议时长 / 简短描述。"""
    parts = [p.strip() for p in prompt.split("---")]
    result = {"body": parts[0] if parts else prompt.strip()}
    for part in parts[1:]:
        if part.startswith("建议时长"):
            result["duration"] = part
        elif part.startswith("简短描述"):
            result["brief"] = part
        else:
            result.setdefault("extra", "")
            result["extra"] += ("\n" if result["extra"] else "") + part
    return result


def build_node_detail(
    resolver: PathResolver,
    root: ObserveRoot,
    task_id: str,
    subtask_seq: int,
    action: str,
    ordinal: int,
) -> dict[str, Any]:
    projected = load_state(resolver, root, task_id)
    data = projected.data
    if not data:
        return {"ok": False, "error": projected.error}

    run_dir = resolver.run_dir(root, task_id)
    art = resolver.artifacts(run_dir)
    subtasks = data.get("subtasks", [])
    subtask = next((s for s in subtasks if int(s.get("seq", -1)) == subtask_seq), None)

    config = resolver_config(resolver)
    agent_config = config.get("agent", {}) if config else {}
    thresholds = agent_config.get("evaluation_thresholds", {})

    ctx = _DetailContext(
        resolver=resolver, art=art, data=data, subtask=subtask,
        subtask_seq=subtask_seq, ordinal=ordinal, task_id=task_id,
        thresholds=thresholds, agent_config=agent_config,
    )

    handler = {
        "Plan": _detail_plan,
        "RefinePrompt": _detail_refine_prompt,
        "GenerateVideo": _detail_generate_video,
        "ExtractFrame": _detail_extract_frame,
        "Validate": _detail_validate,
        "Continue": _detail_continue,
        "RetryVideo": _detail_retry_video,
        "RetryPrompt": _detail_retry_prompt,
        "Replan": _detail_replan,
        "StitchVideo": _detail_stitch,
        "Finish": _detail_finish,
        "Abort": _detail_abort,
    }.get(action, _detail_generic)

    detail = handler(ctx)
    detail.update({"ok": True, "action": action, "subtask_seq": subtask_seq})
    return detail


class _DetailContext:
    def __init__(self, resolver, art, data, subtask, subtask_seq, ordinal, task_id, thresholds, agent_config):
        self.resolver: PathResolver = resolver
        self.art: ArtifactPaths = art
        self.data: dict[str, Any] = data
        self.subtask: dict[str, Any] | None = subtask
        self.subtask_seq: int = subtask_seq
        self.ordinal: int = ordinal
        self.task_id: str = task_id
        self.thresholds: dict[str, Any] = thresholds
        self.agent_config: dict[str, Any] = agent_config

    def ref(self, path: Path) -> dict[str, Any] | None:
        return _file_ref(self.resolver, path)


def resolver_config(resolver: PathResolver) -> dict[str, Any] | None:
    # PathResolver 不持有完整 project config；由 server 注入。见 set_config。
    return getattr(resolver, "_project_config", None)


# ---- 各动作详情 ----------------------------------------------------------

def _detail_plan(ctx: _DetailContext) -> dict[str, Any]:
    plans = ctx.art.all_global_plans()
    versions = []
    for plan_path in plans:
        plan = _read_json(plan_path)
        if plan is None:
            continue
        seq = plan.get("subtask_sequence", [])
        versions.append({
            "version": plan_path.stem,
            "file": ctx.ref(plan_path),
            "task_goal": plan.get("task_goal", ""),
            "scene_summary": plan.get("scene_summary", ""),
            "scene_type": plan.get("scene_type"),
            "subtask_count": len(seq),
            "subtasks": [
                {"seq": s.get("seq"), "goal": s.get("goal", ""),
                 "action_type": s.get("action_type"),
                 "duration": s.get("estimated_duration_seconds")}
                for s in seq
            ],
        })
    diff = _plan_diff(versions[-2], versions[-1]) if len(versions) >= 2 else None
    return {
        "kind": "plan",
        "title": "规划 Plan",
        "initial_frame": ctx.ref(ctx.art.initial_frame()),
        "versions": versions,
        "diff": diff,
    }


def _plan_diff(prev: dict[str, Any], cur: dict[str, Any]) -> dict[str, Any]:
    prev_goals = [s["goal"] for s in prev["subtasks"]]
    cur_goals = [s["goal"] for s in cur["subtasks"]]
    return {
        "from": prev["version"],
        "to": cur["version"],
        "prev_goals": prev_goals,
        "cur_goals": cur_goals,
        "count_before": len(prev_goals),
        "count_after": len(cur_goals),
    }


def _detail_refine_prompt(ctx: _DetailContext) -> dict[str, Any]:
    prompts = ctx.art.all_prompt_attempts(ctx.subtask_seq)
    # ordinal 对应第几次 RefinePrompt（一般首个）；取对应下标，越界则取最后一个
    idx = min(ctx.ordinal - 1, len(prompts) - 1) if prompts else -1
    target = prompts[idx] if idx >= 0 else None
    text = _read_text(target) if target else None
    return {
        "kind": "refine_prompt",
        "title": f"精修 Prompt · ST{ctx.subtask_seq}",
        "goal": ctx.subtask.get("goal") if ctx.subtask else None,
        "start_frame": ctx.ref(ctx.art.start_frame_for(ctx.subtask_seq)),
        "prompt_file": ctx.ref(target) if target else None,
        "blocks": _split_prompt_blocks(text) if text else None,
        "all_prompts": [ctx.ref(p) for p in prompts],
    }


def _detail_generate_video(ctx: _DetailContext) -> dict[str, Any]:
    videos = ctx.art.all_video_attempts(ctx.subtask_seq)
    return {
        "kind": "generate_video",
        "title": f"生成视频 · ST{ctx.subtask_seq}",
        "goal": ctx.subtask.get("goal") if ctx.subtask else None,
        "start_frame": ctx.ref(ctx.art.start_frame_for(ctx.subtask_seq)),
        "videos": [
            {"attempt": _attempt_from_video_name(v), "file": ctx.ref(v)}
            for v in videos
        ],
        "current_ordinal": ctx.ordinal,
    }


def _attempt_from_video_name(path: Path) -> int | None:
    # task_XXX_attempt_YYY.mp4
    stem = path.stem
    if "_attempt_" in stem:
        try:
            return int(stem.rsplit("_attempt_", 1)[1])
        except ValueError:
            return None
    return None


def _detail_extract_frame(ctx: _DetailContext) -> dict[str, Any]:
    return {
        "kind": "extract_frame",
        "title": f"抽取尾帧 · ST{ctx.subtask_seq}",
        "start_frame": ctx.ref(ctx.art.start_frame_for(ctx.subtask_seq)),
        "tail_frame_ffmpeg": ctx.ref(ctx.art.tail_frame_ffmpeg(ctx.subtask_seq)),
        "tail_frame_api": ctx.ref(ctx.art.tail_frame_api(ctx.subtask_seq)),
    }


def _detail_validate(ctx: _DetailContext) -> dict[str, Any]:
    validations = ctx.art.all_validations(ctx.subtask_seq)
    idx = min(ctx.ordinal - 1, len(validations) - 1) if validations else -1
    target = validations[idx] if idx >= 0 else None
    evaluation = _read_json(target) if target else (ctx.subtask.get("evaluation") if ctx.subtask else None)
    scores = _score_rows(evaluation, ctx.thresholds) if evaluation else []
    return {
        "kind": "evaluate",
        "title": f"评估 Evaluate · ST{ctx.subtask_seq}",
        "validation_file": ctx.ref(target) if target else None,
        "tail_frame": ctx.ref(ctx.art.tail_frame_ffmpeg(ctx.subtask_seq)),
        "passed": (evaluation or {}).get("passed"),
        "suggested_action": (evaluation or {}).get("suggested_action"),
        "failure_types": (evaluation or {}).get("failure_types", []),
        "failed_dimensions": (evaluation or {}).get("failed_dimensions", []),
        "overall_fix": (evaluation or {}).get("overall_fix") or (evaluation or {}).get("reason"),
        "issues": (evaluation or {}).get("issues", []),
        "scores": scores,
    }


def _score_rows(evaluation: dict[str, Any], thresholds: dict[str, Any]) -> list[dict[str, Any]]:
    default_th = float(thresholds.get("default", 0.6)) if thresholds else 0.6
    rows = []
    for key in SCORE_KEYS:
        if key not in evaluation:
            continue
        value = evaluation.get(key)
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        threshold = float(thresholds.get(key, default_th)) if thresholds else default_th
        rows.append({
            "key": key,
            "label": SCORE_LABELS.get(key, key),
            "value": round(value, 3),
            "threshold": threshold,
            "passed": value >= threshold,
        })
    return rows


def _detail_continue(ctx: _DetailContext) -> dict[str, Any]:
    subtask = ctx.subtask or {}
    evaluation = subtask.get("evaluation") or {}
    return {
        "kind": "continue",
        "title": f"推进 Continue · ST{ctx.subtask_seq} 通过",
        "goal": subtask.get("goal"),
        "score": evaluation.get("score"),
        "tail_frame": ctx.ref(ctx.art.tail_frame_ffmpeg(ctx.subtask_seq)),
        "next_start_frame": ctx.ref(ctx.art.tail_frame_ffmpeg(ctx.subtask_seq)),
        "scene_memory_update": evaluation.get("scene_memory_update"),
    }


def _detail_retry_video(ctx: _DetailContext) -> dict[str, Any]:
    constraints = ctx.art.all_retry_constraints(ctx.subtask_seq)
    idx = min(ctx.ordinal - 1, len(constraints) - 1) if constraints else -1
    target = constraints[idx] if idx >= 0 else None
    videos = ctx.art.all_video_attempts(ctx.subtask_seq)
    return {
        "kind": "retry_video",
        "title": f"重试(视频) RetryVideo · ST{ctx.subtask_seq}",
        "constraints_file": ctx.ref(target) if target else None,
        "constraints_text": _read_text(target) if target else None,
        "videos_before_after": [
            {"attempt": _attempt_from_video_name(v), "file": ctx.ref(v)} for v in videos
        ],
    }


def _detail_retry_prompt(ctx: _DetailContext) -> dict[str, Any]:
    repairs = ctx.art.all_repairs(ctx.subtask_seq)
    idx = min(ctx.ordinal - 1, len(repairs) - 1) if repairs else -1
    target = repairs[idx] if idx >= 0 else None
    previous_prompt_path = _previous_prompt_for_retry(ctx, idx)
    prev = _read_text(previous_prompt_path) if previous_prompt_path else None
    repaired = _read_text(target) if target else None
    return {
        "kind": "retry_prompt",
        "title": f"重试(修 Prompt) RetryPrompt · ST{ctx.subtask_seq}",
        "repair_file": ctx.ref(target) if target else None,
        "previous_prompt_file": ctx.ref(previous_prompt_path) if previous_prompt_path else None,
        "previous_prompt_blocks": _split_prompt_blocks(prev) if prev else None,
        "repaired_prompt_blocks": _split_prompt_blocks(repaired) if repaired else None,
    }


def _previous_prompt_for_retry(ctx: _DetailContext, repair_idx: int) -> Path | None:
    """给第 N 次 RetryPrompt 找到它真正看到的“修复前 Prompt”。

    主流程里：
    - 第一次修 Prompt 之前，来源是初次 RefinePrompt 产出的 prompt_attempt_001.txt
    - 第 N 次修 Prompt（N > 1）之前，来源是上一次 repair_{N-1}.txt
    """
    if repair_idx < 0:
        return None
    if repair_idx == 0:
        prompts = ctx.art.all_prompt_attempts(ctx.subtask_seq)
        return prompts[0] if prompts else None
    repairs = ctx.art.all_repairs(ctx.subtask_seq)
    previous_idx = repair_idx - 1
    return repairs[previous_idx] if 0 <= previous_idx < len(repairs) else None


def _detail_replan(ctx: _DetailContext) -> dict[str, Any]:
    detail = _detail_plan(ctx)
    detail.update({
        "kind": "replan",
        "title": "重规划 Replan",
    })
    return detail


def _detail_stitch(ctx: _DetailContext) -> dict[str, Any]:
    return {
        "kind": "stitch",
        "title": "拼接 StitchVideo",
        "final_video": ctx.ref(ctx.art.final_video(ctx.task_id)),
        "segments": [
            {"seq": s.get("seq"),
             "file": ctx.ref(ctx.art.video_attempt(int(s.get("seq")), int(s.get("video_attempts", 1))))}
            for s in ctx.data.get("subtasks", []) if s.get("video_attempts")
        ],
    }


def _detail_finish(ctx: _DetailContext) -> dict[str, Any]:
    detail = _detail_stitch(ctx)
    detail.update({"kind": "finish", "title": "完成 Finish"})
    return detail


def _detail_abort(ctx: _DetailContext) -> dict[str, Any]:
    runtime = ctx.data.get("runtime", {})
    # 从 action_history 找最后一个 Abort 的 payload（预算信息）
    abort_payload = {}
    for entry in reversed(runtime.get("action_history", [])):
        if entry.get("action") == "Abort":
            abort_payload = entry.get("payload") or {}
            break
    subtask = ctx.subtask or {}
    return {
        "kind": "abort",
        "title": "中止 Abort",
        "reason": runtime.get("error") or subtask.get("error"),
        "source": abort_payload.get("source"),
        "selected_action": abort_payload.get("selected_action"),
        "budgets": _budget_bars(ctx, subtask, abort_payload),
    }


def _budget_bars(ctx: _DetailContext, subtask: dict[str, Any], abort_payload: dict[str, Any]) -> list[dict[str, Any]]:
    runtime = ctx.data.get("runtime", {})
    agent = ctx.agent_config
    selected = abort_payload.get("selected_action")

    def bar(key: str, label: str, used: int, limit: int, actions: set[str]) -> dict[str, Any]:
        # 已耗尽 = payload 明确指向该预算，或该预算实际用满（无 payload 时的兜底判断）
        exhausted = (selected in actions) or (limit > 0 and used >= limit)
        return {"key": key, "label": label, "used": used, "limit": limit, "exhausted": exhausted}

    return [
        bar("video_retry", "视频重试",
            subtask.get("video_retry_attempts", 0),
            int(agent.get("max_video_retries", 3)), {"retry_video"}),
        bar("prompt_repair", "Prompt 修复",
            subtask.get("repair_attempts", 0),
            int(agent.get("max_prompt_repairs", 3)), {"repair_prompt"}),
        bar("replan", "重规划",
            runtime.get("replan_count", 0),
            int(agent.get("max_replans", 1)), {"replan", "split_subtask"}),
    ]


def _detail_generic(ctx: _DetailContext) -> dict[str, Any]:
    return {
        "kind": "generic",
        "title": "节点详情",
        "subtask": ctx.subtask,
    }
