"use strict";

/* ==========================================================================
 * Agent Dashboard 前端
 * 只读投影：所有数据来自后端 /api/*，前端只负责渲染与轮询。
 * 契约见 dashboard/backend/{server,decision_tree,node_detail}.py。
 * ========================================================================== */

const State = {
  config: { polling: { active_interval_seconds: 3, idle_interval_seconds: 15 }, images_page_size: 24 },
  roots: [],
  currentRoot: null,
  images: [],
  imagePage: 0,
  selectedTaskId: null,
  selectedRunStatus: null,
  tree: null,
  expandedLanes: new Set(),
  selectedNode: null, // {subtask_seq, action, ordinal, id}
  pollTimer: null,
  treeRequestSeq: 0,
  nodeRequestSeq: 0,
  runtimeMetrics: null,
  runtimeExpanded: false,
};

/* ---- DOM 构建助手（textContent 防 XSS）---- */
function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "html") node.innerHTML = v; // 仅用于受控内容
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else node.setAttribute(k, v);
  }
  const kids = Array.isArray(children) ? children : [children];
  for (const c of kids) {
    if (c == null) continue;
    node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
  }
  return node;
}
function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
function $(id) { return document.getElementById(id); }

async function fetchJSON(url) {
  const resp = await fetch(url);
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try { const j = await resp.json(); if (j.error) msg = j.error; } catch (_) {}
    throw new Error(msg);
  }
  return resp.json();
}

function rootQuery() {
  return State.currentRoot ? `root=${encodeURIComponent(State.currentRoot)}` : "";
}

function invalidateInFlightRequests() {
  State.treeRequestSeq += 1;
  State.nodeRequestSeq += 1;
}

async function loadRuntimeMetrics() {
  try {
    State.runtimeMetrics = await fetchJSON("/api/runtime-metrics");
  } catch (e) {
    console.warn("runtime metrics load failed", e);
    State.runtimeMetrics = null;
  }
  renderRuntimeMetrics();
}

function renderRuntimeMetrics() {
  const strip = $("runtime-strip");
  const summary = $("runtime-summary");
  const detail = $("runtime-detail");
  const updatedAt = $("runtime-updated-at");
  const toggle = $("runtime-toggle");
  clear(summary);
  clear(detail);

  const metrics = State.runtimeMetrics;
  if (!metrics) {
    strip.classList.add("hidden");
    return;
  }

  strip.classList.remove("hidden");
  detail.classList.toggle("hidden", !State.runtimeExpanded);
  toggle.textContent = State.runtimeExpanded ? "收起详情" : "展开详情";
  updatedAt.textContent = metrics.generated_at
    ? `更新于 ${new Date(metrics.generated_at * 1000).toLocaleTimeString("zh-CN", { hour12: false })}`
    : "等待运行中指标";

  const cases = metrics.cases || {};
  const session = metrics.session || {};
  const summaryMetrics = metrics.summary || {};
  const resources = metrics.resources || [];
  const chipDefs = [
    {
      label: "运行中 Cases",
      value: `${cases.running_cases || 0}/${cases.max_cases || 0}`,
      tone: metricTone((cases.running_cases || 0), (cases.max_cases || 0)),
      note: `队列 ${cases.queued_cases || 0}`,
    },
    {
      label: "SeedPro",
      value: resourceValue(resources, "seed_pro_chat"),
      tone: resourceTone(resources, "seed_pro_chat"),
    },
    {
      label: "Seedance Submit",
      value: resourceValue(resources, "seedance_submit"),
      tone: resourceTone(resources, "seedance_submit"),
    },
    {
      label: "Seedance Poll",
      value: rpmValue(resources, "seedance_poll"),
      tone: rpmTone(resources, "seedance_poll"),
    },
    {
      label: "最近 429",
      value: String(summaryMetrics.recent_429_60s || 0),
      tone: metricTone(summaryMetrics.recent_429_60s || 0, 1),
      note: "60s",
    },
    {
      label: "HTTP 并发",
      value: `${session.current_http_inflight || 0}/${session.pool_maxsize || 0}`,
      tone: metricTone(session.current_http_inflight || 0, session.pool_maxsize || 0),
      note: "当前请求 / 连接池",
    },
  ];
  chipDefs.forEach((chip) => {
    summary.appendChild(el("div", { class: `runtime-chip tone-${chip.tone || "neutral"}` }, [
      el("span", { class: "runtime-chip-label", text: chip.label }),
      el("span", { class: "runtime-chip-value", text: chip.value }),
      chip.note ? el("span", { class: "runtime-chip-note", text: chip.note }) : null,
    ]));
  });

  detail.appendChild(renderRuntimeSection("Case 并发", [
    ["max_cases", cases.max_cases || 0, `运行中 ${cases.running_cases || 0} · 排队 ${cases.queued_cases || 0} · 完成 ${cases.completed_cases || 0}`],
  ]));
  detail.appendChild(renderRuntimeSection("Session / HTTP", [
    ["pool_connections", session.pool_connections || 0, "连接池数"],
    ["pool_maxsize", session.pool_maxsize || 0, `当前 HTTP 并发: ${session.current_http_inflight || 0}`],
    ["recent_requests_60s", summaryMetrics.recent_requests_60s || 0, "最近 60 秒总请求数"],
    ["avg_retry_delay_seconds_60s", summaryMetrics.avg_retry_delay_seconds_60s || 0, "最近 60 秒平均退避时长"],
  ]));
  resources.forEach((resource) => {
    detail.appendChild(renderRuntimeSection(resource.name, [
      ["max_inflight", resource.max_inflight || 0, `当前占用/总配额: ${resource.current_inflight || 0}/${resource.max_inflight || 0}`],
      ["requests_per_minute", resource.requests_per_minute || 0, `最近 60 秒已发送: ${resource.recent_requests_60s || 0}`],
      ["recent_429_60s", resource.recent_429_60s || 0, "最近 60 秒 429 次数"],
      ["avg_retry_delay_seconds_60s", resource.avg_retry_delay_seconds_60s || 0, "最近 60 秒平均退避时长"],
    ]));
  });
}

function renderRuntimeSection(title, rows) {
  const table = el("div", { class: "runtime-table" });
  table.appendChild(el("div", { class: "runtime-table-head" }, [
    el("span", { text: "参数" }),
    el("span", { text: "当前值" }),
    el("span", { text: "实时监控指标" }),
  ]));
  rows.forEach(([label, value, note]) => {
    table.appendChild(el("div", { class: "runtime-table-row" }, [
      el("span", { class: "runtime-key", text: label }),
      el("span", { class: "runtime-val", text: String(value) }),
      el("span", { class: "runtime-note", text: note }),
    ]));
  });
  return el("div", { class: "runtime-section" }, [
    el("div", { class: "runtime-section-title", text: title }),
    table,
  ]);
}

function findResource(resources, name) {
  return (resources || []).find((item) => item.name === name) || null;
}

function resourceValue(resources, name) {
  const resource = findResource(resources, name);
  if (!resource) return "—";
  return `${resource.current_inflight || 0}/${resource.max_inflight || 0}`;
}

function rpmValue(resources, name) {
  const resource = findResource(resources, name);
  if (!resource) return "—";
  return `${resource.recent_requests_60s || 0}/${resource.requests_per_minute || 0} rpm`;
}

function resourceTone(resources, name) {
  const resource = findResource(resources, name);
  if (!resource) return "neutral";
  return metricTone(resource.current_inflight || 0, resource.max_inflight || 0);
}

function rpmTone(resources, name) {
  const resource = findResource(resources, name);
  if (!resource) return "neutral";
  return metricTone(resource.recent_requests_60s || 0, resource.requests_per_minute || 0);
}

function metricTone(current, limit) {
  if (!limit || limit <= 0) return current > 0 ? "warn" : "neutral";
  const ratio = current / limit;
  if (ratio >= 1) return "err";
  if (ratio >= 0.75) return "warn";
  if (ratio > 0) return "ok";
  return "neutral";
}

/* ==========================================================================
 * 引导：config -> roots -> images
 * ========================================================================== */
async function boot() {
  try {
    State.config = await fetchJSON("/api/config");
  } catch (e) { console.warn("config load failed", e); }

  $("runtime-toggle").addEventListener("click", () => {
    State.runtimeExpanded = !State.runtimeExpanded;
    renderRuntimeMetrics();
  });
  $("root-select").addEventListener("change", async (ev) => {
    await switchRoot(ev.target.value);
  });

  await loadRuntimeMetrics();
  await loadRoots();
  await loadImages();
  scheduleNextPoll();
}

async function switchRoot(rootKey) {
  invalidateInFlightRequests();
  State.currentRoot = rootKey || null;
  State.imagePage = 0;
  State.selectedTaskId = null;
  State.selectedRunStatus = null;
  State.tree = null;
  State.selectedNode = null;
  State.expandedLanes = new Set();
  resetMid();
  resetRight();
  await loadImages();
  scheduleNextPoll();
}

async function loadRoots() {
  const data = await fetchJSON("/api/roots");
  State.roots = data.roots || [];
  const sel = $("root-select");
  clear(sel);
  for (const r of State.roots) {
    sel.appendChild(el("option", { value: r.key, text: r.label }));
  }
  if (State.roots.length) {
    if (!State.roots.some((r) => r.key === State.currentRoot)) {
      State.currentRoot = State.roots[0].key;
    }
    sel.value = State.currentRoot;
  } else {
    State.currentRoot = null;
  }
}

/* ==========================================================================
 * 左栏：输入图片 + 运行状态
 * ========================================================================== */
async function loadImages() {
  const data = await fetchJSON(`/api/images?${rootQuery()}`);
  State.images = data.images || [];
  const pageSize = State.config.images_page_size || 24;
  const pages = Math.max(1, Math.ceil(State.images.length / pageSize));
  if (State.imagePage >= pages) State.imagePage = pages - 1;
  $("images-count").textContent = `${data.count || 0} 张`;
  renderImages();
}

async function refreshRunSummaries() {
  const data = await fetchJSON(`/api/runs?${rootQuery()}`);
  const runs = data.runs || [];
  const summaryByTaskId = new Map(runs.map((run) => [run.task_id, run]));
  const knownTaskIds = new Set(State.images.map((img) => img.task_id));
  const hasUnknownRun = runs.some((run) => !knownTaskIds.has(run.task_id));

  if (hasUnknownRun) {
    await loadImages();
    return;
  }

  State.images = State.images.map((img) => {
    const summary = summaryByTaskId.get(img.task_id);
    if (summary) {
      return {
        ...img,
        has_run: true,
        status: summary.status || "unknown",
      };
    }
    if (img.source === "input") {
      return {
        ...img,
        has_run: false,
        status: "unstarted",
      };
    }
    return {
      ...img,
      status: "unreadable",
    };
  });

  if (State.selectedTaskId) {
    const selected = summaryByTaskId.get(State.selectedTaskId);
    State.selectedRunStatus = selected ? (selected.status || "unknown") : null;
  }

  renderImages();
}

const STATUS_LABEL = {
  done: "完成", running: "运行中", prompt_ready: "运行中", video_ready: "运行中",
  aborted: "中止", failed: "失败", error: "错误", unreadable: "不可读",
  unstarted: "待处理", unknown: "未知",
};

function renderImages() {
  const list = $("image-list");
  clear(list);
  const pageSize = State.config.images_page_size || 24;
  const start = State.imagePage * pageSize;
  const pageItems = State.images.slice(start, start + pageSize);

  for (const img of pageItems) {
    const statusCls = img.status || "unstarted";
    const thumb = img.url
      ? el("img", { class: "image-thumb", src: img.url, loading: "lazy", alt: img.file_name })
      : el("div", { class: "image-thumb", title: "无缩略图" });
    const card = el("div", {
      class: `image-card${img.has_run ? "" : " no-run"}${img.task_id === State.selectedTaskId ? " selected" : ""}`,
      onclick: () => selectImage(img),
    }, [
      thumb,
      el("div", { class: "image-info" }, [
        el("div", { class: "image-name", title: img.file_name, text: img.file_name }),
        el("div", { class: "image-task", title: img.task_id, text: img.task_id }),
        el("span", { class: `status-chip ${statusCls}`, text: STATUS_LABEL[statusCls] || statusCls }),
      ]),
    ]);
    list.appendChild(card);
  }
  renderPager();
}

function renderPager() {
  const pager = $("image-pager");
  clear(pager);
  const pageSize = State.config.images_page_size || 24;
  const total = State.images.length;
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (pages <= 1) return;
  pager.appendChild(el("button", {
    text: "‹", disabled: State.imagePage === 0 ? "" : null,
    onclick: () => { if (State.imagePage > 0) { State.imagePage--; renderImages(); } },
  }));
  pager.appendChild(el("span", { text: `${State.imagePage + 1} / ${pages}` }));
  pager.appendChild(el("button", {
    text: "›", disabled: State.imagePage >= pages - 1 ? "" : null,
    onclick: () => { if (State.imagePage < pages - 1) { State.imagePage++; renderImages(); } },
  }));
}

function selectImage(img) {
  invalidateInFlightRequests();
  if (!img.has_run) {
    State.selectedTaskId = img.task_id;
    State.selectedRunStatus = null;
    State.tree = null;
    State.selectedNode = null;
    State.expandedLanes = new Set();
    renderImages();
    resetMid("该任务尚未运行，无产物可展示");
    resetRight();
    scheduleNextPoll();
    return;
  }
  State.selectedTaskId = img.task_id;
  State.selectedRunStatus = img.status || null;
  State.tree = null;
  State.selectedNode = null;
  State.expandedLanes = new Set();
  renderImages();
  resetRight();
  loadTree(true);
}

/* ==========================================================================
 * 中栏：决策树（泳道流 + attempt 时间线）
 * ========================================================================== */
function resetMid(hint) {
  $("status-bar").classList.add("hidden");
  clear($("lane-flow"));
  const tl = $("lane-timeline");
  clear(tl);
  tl.appendChild(el("div", { class: "empty-hint", text: hint || "从左侧选择一个任务查看其决策树" }));
}

async function loadTree(autoExpand) {
  if (!State.selectedTaskId) return;
  const requestSeq = ++State.treeRequestSeq;
  const requestTaskId = State.selectedTaskId;
  const requestRoot = State.currentRoot;
  try {
    const tree = await fetchJSON(`/api/runs/${encodeURIComponent(requestTaskId)}/tree?${rootQuery()}`);
    if (
      requestSeq !== State.treeRequestSeq
      || requestTaskId !== State.selectedTaskId
      || requestRoot !== State.currentRoot
    ) {
      return;
    }
    State.tree = tree;
    State.selectedRunStatus = tree.status;
    if (!tree.ok) {
      resetMid(`无法读取该任务状态：${tree.error || "未知错误"}`);
      return;
    }
    if (autoExpand && State.expandedLanes.size === 0) {
      // 默认展开当前进行中的泳道（或最后一个子任务泳道）
      const cur = tree.status_bar && tree.status_bar.current_subtask_seq;
      const subtaskLanes = tree.lanes.filter((l) => l.kind === "subtask");
      const target = cur != null ? cur : (subtaskLanes.length ? subtaskLanes[subtaskLanes.length - 1].seq : null);
      if (target != null) State.expandedLanes.add(target);
    }
    if (State.selectedNode && !findNodeInTree(tree, State.selectedNode)) {
      State.selectedNode = null;
      resetRight();
    }
    renderStatusBar(tree.status_bar, tree.meta, tree.instruction);
    renderLaneFlow(tree.lanes);
    renderTimeline(tree.lanes);
  } catch (e) {
    if (
      requestSeq !== State.treeRequestSeq
      || requestTaskId !== State.selectedTaskId
      || requestRoot !== State.currentRoot
    ) {
      return;
    }
    resetMid(`加载失败：${e.message}`);
  }
}

function findNodeInTree(tree, selectedNode) {
  return (tree.lanes || []).some((lane) =>
    (lane.nodes || []).some((node) =>
      node.subtask_seq === selectedNode.subtask_seq
      && node.action === selectedNode.action
      && node.ordinal === selectedNode.ordinal
    )
  );
}

function fmtCost(cost) {
  if (!cost || typeof cost !== "object") return null;
  const parts = [];
  if (cost.total_usd != null) parts.push(`$${Number(cost.total_usd).toFixed(4)}`);
  if (cost.total != null && cost.total_usd == null) parts.push(String(cost.total));
  for (const [k, v] of Object.entries(cost)) {
    if (["total_usd", "total"].includes(k)) continue;
    if (typeof v === "number") parts.push(`${k}:${v}`);
  }
  return parts.length ? parts.join(" · ") : null;
}

function renderStatusBar(sb, meta, instruction) {
  const bar = $("status-bar");
  clear(bar);
  bar.classList.remove("hidden");
  if (!sb) return;

  const statusCls = sb.status === "done" ? "ok" : (["aborted", "failed", "error"].includes(sb.status) ? "err" : "accent");
  const items = [
    ["状态", STATUS_LABEL[sb.status] || sb.status, statusCls],
    ["当前子任务", sb.current_subtask_seq != null ? `ST${sb.current_subtask_seq}` : "—", null],
    ["当前attempt", sb.current_attempt != null ? sb.current_attempt : "—", null],
    ["最近动作", sb.last_action || "—", null],
    ["进度", `${sb.done_count}/${sb.subtask_count}`, null],
    ["重试次数", sb.retry_count != null ? sb.retry_count : "—", null],
    ["重规划", sb.replan_count != null ? sb.replan_count : "—", null],
    ["用时", sb.running_time_seconds != null ? `${Math.round(sb.running_time_seconds)}s` : "—", null],
    ["checkpoint", sb.checkpoint_index != null ? `#${sb.checkpoint_index}` : "—", null],
  ];
  const cost = fmtCost(sb.cost);
  if (cost) items.push(["消费", cost, null]);

  for (const [label, value, cls] of items) {
    bar.appendChild(el("div", { class: "sb-item" }, [
      el("span", { class: "sb-label", text: label }),
      el("span", { class: `sb-value${cls ? " " + cls : ""}`, text: String(value) }),
    ]));
  }
  if (instruction) {
    bar.appendChild(el("div", { class: "sb-note", title: instruction, text: `指令：${instruction}` }));
  }
  if (meta && meta.fell_back) {
    bar.appendChild(el("div", { class: "sb-note warn", text: `⚠ state.json 半写入，已回退至 ${meta.source}` }));
  }
}

function laneStatusOf(lane) {
  if (lane.kind === "subtask" && lane.meta) return lane.meta.status || "pending";
  return null;
}

function renderLaneFlow(lanes) {
  const flow = $("lane-flow");
  clear(flow);
  const ordered = lanes.filter((l) => l.kind !== "plan" && l.kind !== "finish");
  // Plan 在最前，Finish 最后，中间子任务
  const planLane = lanes.find((l) => l.kind === "plan");
  const finishLane = lanes.find((l) => l.kind === "finish");

  const seq = [];
  if (planLane) seq.push(planLane);
  seq.push(...ordered);
  if (finishLane) seq.push(finishLane);

  seq.forEach((lane, idx) => {
    if (idx > 0) {
      // 相邻子任务之间若前一个 done，用绿色 Continue 箭头
      const prev = seq[idx - 1];
      const isContinue = prev.kind === "subtask" && prev.meta && prev.meta.status === "done";
      flow.appendChild(el("span", { class: `flow-arrow${isContinue ? " continue" : ""}`, text: isContinue ? "→✓" : "→" }));
    }
    const st = laneStatusOf(lane);
    const chipChildren = [];
    if (st) chipChildren.push(el("span", { class: `lane-dot ${st}` }));
    chipChildren.push(el("span", { text: lane.title }));
    if (lane.kind === "subtask" && lane.meta) {
      const retries = (lane.meta.video_retry_attempts || 0) + (lane.meta.repair_attempts || 0);
      if (retries > 0) chipChildren.push(el("span", { class: "lane-badge", text: `↻${retries}` }));
    }
    flow.appendChild(el("div", {
      class: `flow-lane kind-${lane.kind}${State.expandedLanes.has(lane.seq) ? " active" : ""}`,
      onclick: () => toggleLane(lane.seq, true),
    }, chipChildren));
  });
}

function toggleLane(seq, scrollTo) {
  if (State.expandedLanes.has(seq)) State.expandedLanes.delete(seq);
  else State.expandedLanes.add(seq);
  renderLaneFlow(State.tree.lanes);
  renderTimeline(State.tree.lanes);
  if (scrollTo && State.expandedLanes.has(seq)) {
    const node = document.querySelector(`.timeline-lane[data-seq="${seq}"]`);
    if (node) node.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function renderTimeline(lanes) {
  const tl = $("lane-timeline");
  clear(tl);
  for (const lane of lanes) {
    tl.appendChild(renderLane(lane));
  }
}

function renderLane(lane) {
  const collapsed = !State.expandedLanes.has(lane.seq);
  const meta = lane.meta || {};

  const metrics = [];
  if (lane.kind === "subtask") {
    if (meta.video_attempts) metrics.push(el("span", { class: "metric-badge", text: `视频×${meta.video_attempts}` }));
    if (meta.video_retry_attempts) metrics.push(el("span", { class: "metric-badge retry", text: `重试×${meta.video_retry_attempts}` }));
    if (meta.repair_attempts) metrics.push(el("span", { class: "metric-badge retry", text: `修Prompt×${meta.repair_attempts}` }));
    if (meta.passed === true) metrics.push(el("span", { class: "metric-badge pass", text: `通过 ${meta.score != null ? meta.score : ""}` }));
    else if (meta.passed === false) metrics.push(el("span", { class: "metric-badge fail", text: "未通过" }));
  }

  const header = el("div", { class: "lane-header", onclick: () => toggleLane(lane.seq, false) }, [
    el("span", { class: "lane-caret", text: "▼" }),
    el("span", { class: "lane-title", text: lane.title }),
    el("span", { class: "lane-goal", title: meta.goal || "", text: meta.goal || (lane.kind === "plan" ? "规划阶段" : lane.kind === "finish" ? "拼接 / 完成" : "") }),
    el("div", { class: "lane-metrics" }, metrics),
  ]);

  const body = el("div", { class: "lane-body" }, [renderNodes(lane)]);

  return el("div", {
    class: `timeline-lane kind-${lane.kind}${collapsed ? " collapsed" : ""}`,
    dataset: { seq: String(lane.seq) },
  }, [header, body]);
}

function renderNodes(lane) {
  const wrap = el("div", { class: "attempt-row" });
  lane.nodes.forEach((node, idx) => {
    if (idx > 0) {
      if (node.is_loopback) {
        wrap.appendChild(el("div", { class: "loop-connector" }, [el("span", { text: "↻ 重试回环" })]));
      } else {
        wrap.appendChild(el("div", { class: "node-arrow", text: "↓" }));
      }
    }
    wrap.appendChild(renderNodeChip(node));
  });
  if (!lane.nodes.length) {
    wrap.appendChild(el("span", { class: "muted", text: "（无动作记录）" }));
  }
  return wrap;
}

function renderNodeChip(node) {
  const isSel = State.selectedNode
    && State.selectedNode.subtask_seq === node.subtask_seq
    && State.selectedNode.action === node.action
    && State.selectedNode.ordinal === node.ordinal;

  const sub = [];
  if (node.subtask_seq > 0) sub.push(`ST${node.subtask_seq}`);
  if (["GenerateVideo", "RefinePrompt", "RetryVideo", "RetryPrompt", "ExtractFrame", "Validate"].includes(node.action)) {
    sub.push(`a${node.attempt}`);
  }
  if (node.ordinal > 1) sub.push(`#${node.ordinal}`);

  return el("div", {
    class: `node-chip action-${node.action}${node.is_loopback ? " loopback" : ""}${isSel ? " selected" : ""}`,
    title: node.reason || node.label,
    onclick: () => selectNode(node),
  }, [
    el("span", { class: "node-label", text: node.label }),
    sub.length ? el("span", { class: "node-sub", text: sub.join(" · ") }) : null,
  ]);
}

/* ==========================================================================
 * 右栏：节点详情
 * ========================================================================== */
function resetRight() {
  const box = $("node-detail");
  clear(box);
  box.appendChild(el("div", { class: "empty-hint", text: "点击中间的节点查看详情" }));
}

async function selectNode(node) {
  const requestSeq = ++State.nodeRequestSeq;
  const requestTaskId = State.selectedTaskId;
  const requestRoot = State.currentRoot;
  State.selectedNode = { subtask_seq: node.subtask_seq, action: node.action, ordinal: node.ordinal, id: node.id };
  renderTimeline(State.tree.lanes);
  const box = $("node-detail");
  clear(box);
  box.appendChild(el("div", { class: "empty-hint", text: "加载中…" }));
  try {
    const q = `${rootQuery()}&subtask_seq=${node.subtask_seq}&action=${encodeURIComponent(node.action)}&ordinal=${node.ordinal}`;
    const detail = await fetchJSON(`/api/runs/${encodeURIComponent(requestTaskId)}/node?${q}`);
    if (
      requestSeq !== State.nodeRequestSeq
      || requestTaskId !== State.selectedTaskId
      || requestRoot !== State.currentRoot
      || !State.selectedNode
      || State.selectedNode.id !== node.id
    ) {
      return;
    }
    renderNodeDetail(detail);
  } catch (e) {
    if (
      requestSeq !== State.nodeRequestSeq
      || requestTaskId !== State.selectedTaskId
      || requestRoot !== State.currentRoot
      || !State.selectedNode
      || State.selectedNode.id !== node.id
    ) {
      return;
    }
    clear(box);
    box.appendChild(el("div", { class: "err-box", text: `详情加载失败：${e.message}` }));
  }
}

function renderNodeDetail(d) {
  const box = $("node-detail");
  clear(box);
  if (!d || !d.ok) {
    box.appendChild(el("div", { class: "err-box", text: `无法解析节点：${(d && d.error) || "未知"}` }));
    return;
  }
  box.appendChild(el("div", { class: "detail-title", text: d.title || d.kind }));
  const renderer = DETAIL_RENDERERS[d.kind] || renderGeneric;
  renderer(box, d);
}

/* ---- ref 助手 ---- */
function imgRef(ref, alt) {
  if (!ref) return el("div", { class: "file-missing", text: "（无此产物）" });
  if (!ref.exists) return el("div", { class: "file-missing", text: `${ref.name}：文件不存在` });
  return el("img", { class: "detail-img", src: ref.url, alt: alt || ref.name, loading: "lazy" });
}
function section(title, children) {
  return el("div", { class: "detail-section" }, [
    title ? el("h4", { text: title }) : null,
    ...(Array.isArray(children) ? children : [children]),
  ]);
}
function kv(k, v, cls) {
  return el("div", { class: "kv" }, [
    el("span", { class: "k", text: k }),
    el("span", { class: `v${cls ? " " + cls : ""}`, text: v == null || v === "" ? "—" : String(v) }),
  ]);
}
function promptBlocks(blocks, tagPrefix) {
  if (!blocks) return el("div", { class: "file-missing", text: "（无 prompt 内容）" });
  const out = [];
  if (blocks.body) out.push(el("div", { class: "prompt-block" }, blocks.body));
  if (blocks.duration) out.push(el("div", { class: "prompt-block sub" }, [el("span", { class: "prompt-tag", text: "建议时长" }), blocks.duration.replace(/^建议时长[:：]?/, "")]));
  if (blocks.brief) out.push(el("div", { class: "prompt-block sub" }, [el("span", { class: "prompt-tag", text: "简短描述" }), blocks.brief.replace(/^简短描述[:：]?/, "")]));
  if (blocks.extra) out.push(el("div", { class: "prompt-block sub" }, blocks.extra));
  return el("div", {}, out);
}

/* ---- 各 kind 渲染器 ---- */
const DETAIL_RENDERERS = {
  plan: renderPlan,
  replan: renderPlan,
  refine_prompt: renderRefinePrompt,
  generate_video: renderGenerateVideo,
  extract_frame: renderExtractFrame,
  evaluate: renderEvaluate,
  continue: renderContinue,
  retry_video: renderRetryVideo,
  retry_prompt: renderRetryPrompt,
  stitch: renderStitch,
  finish: renderStitch,
  abort: renderAbort,
  generic: renderGeneric,
};

function renderPlan(box, d) {
  if (d.initial_frame) box.appendChild(section("首帧图", imgRef(d.initial_frame, "首帧")));
  if (d.diff) {
    box.appendChild(section(`子任务序列变化 (${d.diff.from} → ${d.diff.to})`, [
      kv("变化前", `${d.diff.count_before} 个子任务`),
      kv("变化后", `${d.diff.count_after} 个子任务`),
      el("div", { class: "diff-grid" }, [
        el("div", { class: "diff-col" }, [
          el("h5", { text: `旧 (${d.diff.from})` }),
          ...d.diff.prev_goals.map((g) => el("div", { class: "diff-item removed", text: g })),
        ]),
        el("div", { class: "diff-col" }, [
          el("h5", { text: `新 (${d.diff.to})` }),
          ...d.diff.cur_goals.map((g) => el("div", { class: "diff-item added", text: g })),
        ]),
      ]),
    ]));
  }
  (d.versions || []).forEach((v) => {
    const rows = [
      kv("任务目标", v.task_goal),
      kv("场景类型", v.scene_type),
      kv("子任务数", v.subtask_count),
    ];
    const subs = (v.subtasks || []).map((s) =>
      el("div", { class: "diff-item", text: `ST${s.seq} · ${s.action_type || ""} · ${s.duration || "?"}s — ${s.goal}` })
    );
    box.appendChild(section(`版本 ${v.version}`, [...rows, ...subs]));
  });
}

function renderRefinePrompt(box, d) {
  box.appendChild(section("子任务目标", kv("goal", d.goal)));
  if (d.start_frame) box.appendChild(section("起始帧", imgRef(d.start_frame, "起始帧")));
  box.appendChild(section("精修后的 Prompt", promptBlocks(d.blocks)));
  if (d.prompt_file && d.prompt_file.name) box.appendChild(el("div", { class: "muted", text: `文件：${d.prompt_file.name}` }));
}

function renderGenerateVideo(box, d) {
  box.appendChild(section("子任务目标", kv("goal", d.goal)));
  const videos = d.videos || [];
  if (!videos.length) { box.appendChild(el("div", { class: "file-missing", text: "（无视频产物）" })); return; }
  const existing = videos.filter((v) => v.file && v.file.exists);
  if (!existing.length) { box.appendChild(el("div", { class: "file-missing", text: "（视频文件不存在）" })); return; }
  const tabsWrap = el("div", { class: "video-tabs" });
  const stage = el("div", {});
  const metaBox = el("div", { class: "video-meta" });

  function showVideo(i) {
    Array.from(tabsWrap.children).forEach((c, idx) => c.classList.toggle("active", idx === i));
    clear(stage);
    clear(metaBox);
    const v = existing[i];
    stage.appendChild(el("video", { class: "detail-video", src: v.file.url, controls: "" }));
    loadVideoInfo(v.file.path, metaBox);
  }
  existing.forEach((v, i) => {
    tabsWrap.appendChild(el("div", { class: "video-tab", text: `attempt ${v.attempt != null ? v.attempt : i + 1}`, onclick: () => showVideo(i) }));
  });
  box.appendChild(section(`视频 (${existing.length} 个 attempt)`, [tabsWrap, stage, metaBox]));
  const preferredIdx = existing.findIndex((v) => v.attempt === d.current_ordinal);
  showVideo(preferredIdx >= 0 ? preferredIdx : existing.length - 1);
}

async function loadVideoInfo(path, metaBox) {
  try {
    const info = await fetchJSON(`/api/video-info?path=${encodeURIComponent(path)}`);
    clear(metaBox);
    if (!info.available) { metaBox.appendChild(el("span", { text: "ffprobe 不可用" })); return; }
    if (info.width) metaBox.appendChild(el("span", { text: `${info.width}×${info.height}` }));
    if (info.duration_seconds) metaBox.appendChild(el("span", { text: `${info.duration_seconds}s` }));
    if (info.fps) metaBox.appendChild(el("span", { text: `${info.fps}fps` }));
    if (info.size_bytes) metaBox.appendChild(el("span", { text: `${(info.size_bytes / 1024 / 1024).toFixed(1)}MB` }));
  } catch (_) {}
}

function renderExtractFrame(box, d) {
  box.appendChild(section("首尾帧对照", el("div", { class: "frame-pair" }, [
    el("div", { class: "frame-cell" }, [imgRef(d.start_frame, "起始帧"), el("div", { class: "cap", text: "起始帧" })]),
    el("div", { class: "frame-cell" }, [imgRef(d.tail_frame_ffmpeg, "尾帧"), el("div", { class: "cap", text: "尾帧 (ffmpeg)" })]),
  ])));
  if (d.tail_frame_api && d.tail_frame_api.exists) {
    box.appendChild(section("API 尾帧", imgRef(d.tail_frame_api, "API 尾帧")));
  }
}

function renderEvaluate(box, d) {
  const passCls = d.passed === true ? "ok" : (d.passed === false ? "err" : null);
  box.appendChild(section("评估结论", [
    kv("是否通过", d.passed === true ? "通过 ✓" : (d.passed === false ? "未通过 ✗" : "—"), passCls),
    kv("建议动作", d.suggested_action),
    d.overall_fix ? kv("总体修复", d.overall_fix) : null,
  ]));
  if (d.scores && d.scores.length) {
    box.appendChild(section("8 维评分（黄线=阈值）", d.scores.map(renderScoreRow)));
  }
  if (d.failure_types && d.failure_types.length) {
    box.appendChild(section("失败类型", d.failure_types.map((t) => el("span", { class: "pill err", text: t }))));
  }
  if (d.failed_dimensions && d.failed_dimensions.length) {
    box.appendChild(section("未达标维度", d.failed_dimensions.map((t) => el("span", { class: "pill warn", text: t }))));
  }
  if (d.issues && d.issues.length) {
    box.appendChild(section("问题清单", d.issues.map((it) =>
      el("div", { class: "issue-item", text: typeof it === "string" ? it : JSON.stringify(it) })
    )));
  }
  if (d.tail_frame) box.appendChild(section("被评估尾帧", imgRef(d.tail_frame, "尾帧")));
}

function renderScoreRow(s) {
  const pct = Math.max(0, Math.min(1, s.value)) * 100;
  const thPct = Math.max(0, Math.min(1, s.threshold)) * 100;
  return el("div", { class: "score-row" }, [
    el("span", { class: "score-name", title: s.key, text: s.label }),
    el("div", { class: "score-track" }, [
      el("div", { class: `score-fill ${s.passed ? "pass" : "fail"}`, style: `width:${pct}%` }),
      el("div", { class: "score-threshold", style: `left:${thPct}%` }),
    ]),
    el("span", { class: "score-val" }, [
      document.createTextNode(s.value.toFixed(2)),
      el("span", { class: "th", text: ` /${s.threshold.toFixed(2)}` }),
    ]),
  ]);
}

function renderContinue(box, d) {
  box.appendChild(section("推进结论", [
    kv("子任务目标", d.goal),
    kv("总分", d.score),
  ]));
  box.appendChild(section("尾帧 → 下段起始帧", imgRef(d.tail_frame, "尾帧")));
  if (d.scene_memory_update) {
    box.appendChild(section("场景记忆更新", el("div", { class: "prompt-block", text: typeof d.scene_memory_update === "string" ? d.scene_memory_update : JSON.stringify(d.scene_memory_update, null, 2) })));
  }
}

function renderRetryVideo(box, d) {
  if (d.constraints_text) {
    box.appendChild(section("重试约束（必须修复项）", el("div", { class: "prompt-block", text: d.constraints_text })));
  } else {
    box.appendChild(section("重试约束", el("div", { class: "file-missing", text: "（无约束文件）" })));
  }
  const vids = (d.videos_before_after || []).filter((v) => v.file && v.file.exists);
  if (vids.length) {
    box.appendChild(section("重试前后视频对比", vids.map((v) => el("div", { style: "margin-bottom:10px" }, [
      el("div", { class: "muted", text: `attempt ${v.attempt != null ? v.attempt : "?"}` }),
      el("video", { class: "detail-video", src: v.file.url, controls: "" }),
    ]))));
  }
}

function renderRetryPrompt(box, d) {
  box.appendChild(section("修复前 Prompt", promptBlocks(d.previous_prompt_blocks)));
  box.appendChild(section("修复后 Prompt", promptBlocks(d.repaired_prompt_blocks)));
  if (d.repair_file && d.repair_file.name) box.appendChild(el("div", { class: "muted", text: `文件：${d.repair_file.name}` }));
}

function renderStitch(box, d) {
  if (d.final_video && d.final_video.exists) {
    box.appendChild(section("最终视频", [
      el("video", { class: "detail-video", src: d.final_video.url, controls: "" }),
    ]));
    const metaBox = el("div", { class: "video-meta" });
    box.appendChild(metaBox);
    loadVideoInfo(d.final_video.path, metaBox);
  } else {
    box.appendChild(section("最终视频", el("div", { class: "file-missing", text: "（尚未生成最终视频）" })));
  }
  const segs = (d.segments || []).filter((s) => s.file && s.file.exists);
  if (segs.length) {
    box.appendChild(section(`片段 (${segs.length})`, segs.map((s) => el("div", { style: "margin-bottom:8px" }, [
      el("div", { class: "muted", text: `ST${s.seq}` }),
      el("video", { class: "detail-video", src: s.file.url, controls: "" }),
    ]))));
  }
}

function renderAbort(box, d) {
  box.appendChild(section("中止信息", [
    kv("原因", d.reason, "err"),
    kv("触发源", d.source),
    kv("选中动作", d.selected_action),
  ]));
  if (d.budgets && d.budgets.length) {
    box.appendChild(section("预算消费（红色=已耗尽）", d.budgets.map(renderBudgetBar)));
  }
}

function renderBudgetBar(b) {
  const pct = b.limit > 0 ? Math.min(100, (b.used / b.limit) * 100) : 0;
  return el("div", { class: "budget-row" }, [
    el("div", { class: "budget-head" }, [
      el("span", { text: `${b.label} ${b.used}/${b.limit}` }),
      b.exhausted ? el("span", { class: "exhausted-tag", text: "已耗尽" }) : null,
    ]),
    el("div", { class: "budget-track" }, [
      el("div", { class: `budget-fill${b.exhausted ? " exhausted" : ""}`, style: `width:${pct}%` }),
    ]),
  ]);
}

function renderGeneric(box, d) {
  const subtask = d.subtask;
  if (!subtask) { box.appendChild(el("div", { class: "muted", text: "无更多详情" })); return; }
  box.appendChild(section("子任务快照", el("div", { class: "prompt-block", text: JSON.stringify(subtask, null, 2) })));
}

/* ==========================================================================
 * 轮询：运行中高频，结束后低频
 * ========================================================================== */
function isRunning() {
  const s = State.selectedRunStatus;
  return s && !["done", "aborted", "failed", "error"].includes(s);
}

function scheduleNextPoll() {
  if (State.pollTimer) clearTimeout(State.pollTimer);
  const p = State.config.polling || {};
  const interval = (isRunning() ? (p.active_interval_seconds || 3) : (p.idle_interval_seconds || 15)) * 1000;
  const ind = $("poll-indicator");
  ind.className = "poll-indicator " + (isRunning() ? "active" : "");
  State.pollTimer = setTimeout(pollTick, interval);
}

async function pollTick() {
  const ind = $("poll-indicator");
  ind.classList.add("polling");
  try {
    await loadRuntimeMetrics();
    // 运行中任务高频轮询时只刷 run 摘要，降低整栏重建和目录扫描频率。
    if (State.selectedTaskId && isRunning()) await refreshRunSummaries();
    else await loadImages();

    // 当前选中任务仍走完整树刷新，保留展开态与选中节点。
    if (State.selectedTaskId && State.tree) {
      await loadTree(false);
    }
  } catch (e) {
    console.warn("poll failed", e);
  } finally {
    ind.classList.remove("polling");
    scheduleNextPoll();
  }
}

window.addEventListener("DOMContentLoaded", boot);
