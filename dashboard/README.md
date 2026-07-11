# Agent Dashboard

`dashboard/` 是 `embodied_agent2.0` 的只读运行可视化面板，用来监控 `data/` 下各个输出根中的 Agent 运行状态。

## 目录结构

```text
dashboard/
├─ backend/          # 标准库 HTTP 服务、状态投影、决策树与节点详情
├─ config/           # dashboard 自身配置
├─ frontend/         # 原生 HTML/CSS/JS 单页
└─ README.md
```

## 功能概览

- 左栏：`data/input/` 输入图列表，以及当前观测根下对应 run 的状态。
- 中栏：Agent 决策树，按子任务泳道展示，可展开查看 attempt 时间线。
- 右栏：节点详情，包括 Plan / RefinePrompt / GenerateVideo / Evaluate / Retry / Abort / Finish 等动作的友好化展示。
- 观测根：自动扫描 `data/` 下匹配 `include_globs` 且包含至少一个 `*/state.json` 的目录。
- 轮询：运行中高频轮询，结束后降频。

## 启动方式

在项目根目录执行：

```powershell
python -m dashboard.backend.server
```

默认监听地址来自 [config/dashboard.yaml](file:///d:/实习/embodied_agent2.0/dashboard/config/dashboard.yaml)：

- `host: 127.0.0.1`
- `port: 8770`

也可以通过命令行覆盖：

```powershell
python -m dashboard.backend.server --host 0.0.0.0 --port 8771
python -m dashboard.backend.server --config dashboard/config/dashboard.yaml
```

启动后访问：

```text
http://127.0.0.1:8770
```

## 依赖

- Python 3.10+
- `PyYAML`
- `ffprobe`

说明：

- `PyYAML` 用于读取 `dashboard.yaml` 和主项目 `config/default.yaml`
- `ffprobe` 用于右栏视频元信息展示；不可用时页面仍可工作，只是不显示分辨率/时长/fps

## 配置说明

配置文件：[`dashboard/config/dashboard.yaml`](file:///d:/实习/embodied_agent2.0/dashboard/config/dashboard.yaml)

关键配置项：

- `server.host` / `server.port`：服务监听地址
- `polling.active_interval_seconds`：运行中任务轮询间隔
- `polling.idle_interval_seconds`：结束任务轮询间隔
- `observe.data_dir`：观测根父目录
- `observe.include_globs`：观测根发现规则
- `observe.state_filename`：run 判定文件
- `project_config`：主项目配置路径
- `frontend.images_page_size`：左栏分页大小

## 观测根规则

后端不会写死 `output`、`output_test1` 之类的目录名，而是按以下规则自动发现：

1. 从 `observe.data_dir` 开始扫描
2. 子目录名匹配 `observe.include_globs`
3. 目录内至少存在一个 `*/state.json`

只有满足以上条件的目录才会出现在前端“观测根”下拉框里。

## 数据读取策略

- 优先读取 `state.json`
- 如果 `state.json` 正在被写入，无法完整解析，则回退到最新可解析的 `checkpoints/checkpoint_*.json`
- 所有产物路径都基于物理 `run_dir` 和命名模板重新推导，不信任 `state.json` 内嵌绝对路径
- 所有文件访问都经过白名单校验，限制在观测根和 `input_dir` 范围内

## 已提供的接口

- `GET /api/config`
- `GET /api/roots`
- `GET /api/images?root=...`
- `GET /api/runs?root=...`
- `GET /api/runs/{task_id}/tree?root=...`
- `GET /api/runs/{task_id}/node?root=...&subtask_seq=...&action=...&ordinal=...`
- `GET /api/file?path=...`
- `GET /api/video-info?path=...`

## 当前实现约束

- 前端使用原生 DOM 渲染，没有引入框架或构建链
- 后端使用 `http.server`，适合本地监控，不是生产公网服务
- 轮询期间优先保证“当前选中任务”的可观测性，左栏状态刷新做了轻量化处理

## 后续建议

- 给 `/api/runs` 增加缓存层，进一步减少高频轮询下的文件读取
- 增加前端筛选项，例如只看 `running / aborted / failed`
- 给重要交互补浏览器自动化回归，覆盖切根、快速切节点、运行中轮询三个场景
