# Agent Video Upgrade

## 系统设计总览

![视频生成 Agent Runtime 系统设计总览](docs/assets/agent_system_design.svg)

### 整体方案概览

本项目面向“首帧图像到多步骤视频”的合成数据生产场景，将传统固定工作流升级为具备规划、执行、评估和恢复能力的 Agent Runtime。系统首先由规划模型理解输入图片中的场景、物体和机械臂状态，并拆解成一组可连续执行的视频子任务；随后按子任务逐段生成视频，并通过“上一段尾帧作为下一段首帧”的滚动生成机制，尽量保持主体一致性和动作连续性。

在每段视频生成后，系统会引入 VLM 对完整视频进行自动化质量评估，从动作完成度、主体一致性、镜头稳定性、尾帧可用性、机械臂形态等多个维度判断结果是否可用。评估结果不会直接交给模型自由决定，而是先经过结构化规范化和确定性阈值门控，再由 `DecisionEngine` 统一选择继续、修复 Prompt、重试视频、重规划剩余任务或终止流程，从而形成可控、可追踪的闭环恢复机制。

工程层面，系统将 Prompt、配置、模型调用、工具动作、状态管理和并发资源保护拆分为独立模块。批量运行时支持 Case 级并发，但单个 Case 内部保持串行执行，以保证尾帧依赖和场景记忆的语义正确；外部 API 调用通过连接池、并发信号量、RPM 限流和 429 指数退避进行统一保护。同时，运行状态、重试次数、资源池压力和任务进度会持续写入指标文件，并可通过 Dashboard 观察，实现从生成链路到质量闭环再到运行监控的完整交付。

## 目录结构

```text
upgrade/
  config/
    default.yaml               # 模型、路径、Agent 决策预算、视频参数
  prompts/
    planning_prompt.txt
    refine_prompt.txt
    evaluate_frame_prompt.txt
    repair_prompt.txt
  src/agent_video/
    agents/
      workflow_agent.py        # 唯一主控 Agent，只负责循环、调度和 checkpoint
      decision_engine.py       # 决策器，独立决定下一步 Action
      actions.py               # Action 定义
    tools/
      planner_tool.py
      refine_prompt_tool.py
      generate_video_tool.py
      extract_frame_tool.py
      validation_tool.py
      retry_video_tool.py
      retry_prompt_tool.py
      replan_tool.py
      stitch_video_tool.py
      checkpoint_tool.py
    workflows/
      video_generation_workflow.py  # Action 图谱说明
    services/                  # 模型调用、ffmpeg、校验、记忆更新等底层能力
    models/                    # Seed2.0Pro / Seedance API 客户端
    concurrency/               # 全局 session、API 资源池、限流与退避
    state.py                   # WorkflowState / PlanningState / ExecutionState / RuntimeState
  data/input/                  # 输入图片
  data/output/                 # 正式输出与 checkpoints
  data/temp/                   # 临时文件
  logs/                        # 日志
  run_agent.py                 # 命令行入口
  .env.example                 # 环境变量模板
  requirements.txt
```

## 安装

```bash
cd embodied_agent2.0
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## 配置

复制环境变量模板：

```bash
copy .env.example .env
```

真实调用 API 时填写：

```text
SEED_PRO_API_KEY=...
SEEDANCE_API_KEY=...
```

然后修改 `config/default.yaml`：

```yaml
project:
  dry_run: false
  default_instruction: 根据输入首帧图识别场景中的物体与机械臂状态，规划可逐段生成的视频子任务，并逐段生成、续帧和拼接完整视频。

models:
  seed_pro:
    api_base: https://your-seed-pro-api-base.example.com/v1/chat/completions
    model: your-seed-pro-endpoint-id
  seedance:
    submit_url: https://your-seedance-api-base.example.com/v1/contents/generations/tasks
    query_url: https://your-seedance-api-base.example.com/v1/contents/generations/tasks
    model: your-seedance-endpoint-id
```

`model` 可以填写对应平台的 Endpoint ID。注意 `seed_pro.model` 需要是支持图片理解/文本规划的 Endpoint，`seedance.model` 需要是视频生成 Endpoint；两者不一定能复用同一个 Endpoint。真实 API 地址、内部服务域名和 Endpoint ID 建议放在本地私有配置文件中，例如 `config/local.yaml`，不要提交到公开仓库。

## 运行

查看参数：

```bash
python run_agent.py --help
```

真实运行：

```bash
python run_agent.py --real-run
```

指定单张图片运行：

```bash
python run_agent.py --image data/input/example.jpg --real-run
```

指定其他批量输入目录：

```bash
python run_agent.py --input-dir data/input --real-run
```

并行处理多条 case：

```bash
python run_agent.py --input-dir data/input --max-cases 4 --real-run
```

常用覆盖参数：

```bash
python run_agent.py ^
  --image data/input/example.jpg ^
  --task-id exp_001 ^
  --max-subtasks 6 ^
  --max-attempts 2 ^
  --max-cases 4 ^
  --real-run
```

## Agent 流程

```text
Start
  → Load WorkflowState
  → DecisionEngine.decide(state)
  → Action
  → Tool.run(state)
  → Save Checkpoint
  → DecisionEngine.decide(state)
  → ...
  → Final Video / Abort
```

支持的 Action：

```text
Plan
RefinePrompt
GenerateVideo
ExtractFrame
Validate
Continue
RetryVideo
RetryPrompt
Replan
StitchVideo
Finish
Abort
```

Decision 不写在 Workflow 里：

```text
WorkflowAgent
  ↓
DecisionEngine
  ↓
Action
  ↓
Tool
  ↓
WorkflowState
```

每次运行都会持续保存：

```text
data/output/{task_id}/state.json
data/output/{task_id}/checkpoints/checkpoint_0001.json
data/output/{task_id}/tasks/global_plan_v001.json
data/output/{task_id}/tasks/task_xxx/
data/output/{task_id}/videos/task_xxx/
data/output/{task_id}/frames/
data/output/{task_id}/final/{task_id}_final.mp4
logs/agent.log
```

## WorkflowState

`WorkflowState` 会被不停维护，不只保存最终结果。

```text
InputState:
  initial_frame
  instruction
  task_id
  config

PlanningState:
  objects
  subjects
  subtasks
  global_plan
  global_plan_path
  plan_version

ExecutionState:
  current_task
  current_prompt
  current_video
  current_frame
  finished_task
  remaining_task

RuntimeState:
  retry_count
  replan_count
  running_time_seconds
  cost
  error
  status
  last_action
  last_decision
  checkpoint_index
  action_history
```

每个 `SubtaskState` 还会保存 `validation_history` 和 `recovery_history`。前者保留历次逐维评分，后者保留每轮失败的具体修复策略；`action_history[].payload` 中也能直接看到当时采用该策略的原因和指令。

重试预算相互独立：`video_retry_attempts` 只统计 `RetryVideo` 动作，`repair_attempts` 只统计 `RetryPrompt`，`runtime.replan_count` 统计全局 `Replan`。`video_attempts` 仅表示该子任务实际生成过多少次视频，用于产物编号，不再作为 RetryVideo 预算。

## 完整视频评估与恢复

校验会将当前子任务的完整视频作为 `video_url` 多模态输入发送给 SeedPro，并通过 `evaluation_video_fps` 控制模型的视频采样频率。模型基于完整时序和尾帧输出：

```text
action_score
object_score
camera_score
motion_score
consistency_score
tail_score
robot_score
hallucination_free_score
failure_types
issues[]: type / severity / evidence / fix
overall_fix
suggested_action
```

模型输出先经过结构规范化，再由 `config/default.yaml` 中的八个维度阈值做确定性门控；不计算综合分。通过时直接继续，失败时优先执行 VLM 的 `suggested_action`，并将 `overall_fix` 和 `issues[].fix` 传入对应恢复工具。只有模型输出异常、建议与门控冲突或预算不可用时，才按 `RetryVideo → RetryPrompt → Replan → Abort` 兜底。

## 关键设计

- `WorkflowAgent` 不再写决策逻辑，只负责加载状态、调用 `DecisionEngine`、执行 Tool、保存 checkpoint。
- `DecisionEngine` 是纯决策层，只读 `WorkflowState` 并返回 `Action`。
- `tools/` 每个文件只封装一个动作，便于替换、插桩和单测。
- Prompt 全部外置在 `prompts/`。
- 模型参数、路径、开关全部在 `config/default.yaml`。
- 批量运行支持通过 `--max-cases` 控制 case 级并发；每条 case 内部仍保持串行 Agent workflow。
- 外部 API 调用通过全局连接池、资源池、RPM 限流和指数退避统一保护，避免并发时打爆上游限额。
- `state.json` 是最新状态，`checkpoints/` 保存每一步历史。
- 视觉评估失败时，`DecisionEngine` 优先执行 VLM 的 `retry_video`、`repair_prompt`、`split_subtask` 或 `replan` 建议；固定规则只作为异常兜底。
