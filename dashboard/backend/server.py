"""Dashboard HTTP server (stdlib only).

只读投影：不写任何产物，仅读取观测根下的 state/checkpoint/产物文件。
路由：
  GET  /                         -> 前端 index.html
  GET  /app.js /styles.css       -> 静态资源
  GET  /api/config               -> 前端所需运行配置（轮询间隔、分页等）
  GET  /api/roots                -> 自动发现的观测根列表
  GET  /api/runtime-metrics      -> 全局并发/限流运行态快照
  GET  /api/images               -> data/input 下图片 + 在指定 root 下的运行状态
  GET  /api/runs?root=KEY        -> 该观测根下所有 run 摘要
  GET  /api/runs/{id}/tree?root= -> 决策树（泳道 + attempt 时间线 + 状态条）
  GET  /api/runs/{id}/node?...   -> 单节点友好化详情
  GET  /api/file?path=           -> 安全文件服务（图片/文本），带路径白名单校验
  GET  /api/video-info?path=     -> ffprobe 视频信息
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

BACKEND_DIR = Path(__file__).resolve().parent
DASHBOARD_DIR = BACKEND_DIR.parent
PROJECT_ROOT = DASHBOARD_DIR.parent
FRONTEND_DIR = DASHBOARD_DIR / "frontend"

sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(DASHBOARD_DIR))

from backend.config import load_dashboard_config  # noqa: E402
from backend import decision_tree, media, node_detail, projection  # noqa: E402
from backend.paths import PathResolver  # noqa: E402


class DashboardState:
    """进程级共享状态：配置 + 解析器。"""

    def __init__(self, dashboard_config_path: Path) -> None:
        self.config = load_dashboard_config(dashboard_config_path, PROJECT_ROOT)
        self.resolver = PathResolver(self.config)
        # 让 node_detail 能取到 project config（阈值/预算）
        setattr(self.resolver, "_project_config", self.config["project"])


STATE: DashboardState | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentDashboard/1.0"

    # ---- 基础响应工具 ----
    def _json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _text(self, text: str, content_type: str = "text/plain; charset=utf-8", status: int = 200) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _static(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._json({"error": "not found"}, status=404)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_file_with_range(self, file_path: Path, content_type: str) -> None:
        """支持 Range 的文件服务（视频拖动播放必需）。"""
        file_size = file_path.stat().st_size
        range_header = self.headers.get("Range")
        if range_header and range_header.startswith("bytes="):
            start_s, _, end_s = range_header[len("bytes="):].partition("-")
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else file_size - 1
            start = max(0, start)
            end = min(end, file_size - 1)
            length = end - start + 1
            self.send_response(206)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.end_headers()
            with file_path.open("rb") as fh:
                fh.seek(start)
                self.wfile.write(fh.read(length))
        else:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(file_size))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            with file_path.open("rb") as fh:
                self.wfile.write(fh.read())

    # ---- 路由 ----
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route = parsed.path
        query = parse_qs(parsed.query)
        try:
            self._route(route, query)
        except BrokenPipeError:
            pass
        except Exception as exc:  # 保底：任何异常都返回 JSON，避免半截响应
            self._json({"error": f"{type(exc).__name__}: {exc}"}, status=500)

    def _route(self, route: str, query: dict) -> None:
        assert STATE is not None
        resolver = STATE.resolver

        if route in ("/", "/index.html"):
            self._static(FRONTEND_DIR / "index.html", "text/html; charset=utf-8")
            return
        if route == "/app.js":
            self._static(FRONTEND_DIR / "app.js", "application/javascript; charset=utf-8")
            return
        if route == "/styles.css":
            self._static(FRONTEND_DIR / "styles.css", "text/css; charset=utf-8")
            return

        if route == "/api/config":
            self._json(self._client_config())
            return
        if route == "/api/roots":
            self._json({"roots": [
                {"key": r.key, "label": r.label} for r in resolver.discover_roots()
            ]})
            return
        if route == "/api/runtime-metrics":
            self._json(self._runtime_metrics())
            return
        if route == "/api/images":
            self._json(self._images(query))
            return
        if route == "/api/runs":
            self._json(self._runs(query))
            return
        if route == "/api/file":
            self._file(query)
            return
        if route == "/api/video-info":
            raw = _first(query, "path")
            self._json(media.video_info(resolver, STATE.config, raw or ""))
            return

        # /api/runs/{id}/tree  与  /api/runs/{id}/node
        if route.startswith("/api/runs/") and route.endswith("/tree"):
            task_id = unquote(route[len("/api/runs/"):-len("/tree")])
            self._tree(task_id, query)
            return
        if route.startswith("/api/runs/") and route.endswith("/node"):
            task_id = unquote(route[len("/api/runs/"):-len("/node")])
            self._node(task_id, query)
            return

        self._json({"error": f"unknown route: {route}"}, status=404)

    # ---- 各接口实现 ----
    def _client_config(self) -> dict:
        assert STATE is not None
        cfg = STATE.config
        polling = cfg.get("polling", {})
        frontend = cfg.get("frontend", {})
        return {
            "polling": {
                "active_interval_seconds": polling.get("active_interval_seconds", 3),
                "idle_interval_seconds": polling.get("idle_interval_seconds", 15),
            },
            "images_page_size": frontend.get("images_page_size", 24),
        }

    def _resolve_root(self, query: dict):
        assert STATE is not None
        root_key = _first(query, "root")
        roots = STATE.resolver.discover_roots()
        if not roots:
            return None
        if root_key:
            for r in roots:
                if r.key == root_key:
                    return r
            return None
        return roots[0]

    def _images(self, query: dict) -> dict:
        """左栏任务列表 = data/input 图片 ∪ 该观测根下的所有 run。

        监控场景下观测根可能来自任意历史输入批次，其 run 的输入图未必还在
        data/input 中。为保证「每个 run 都可达」，把这类孤儿 run 也并入列表，
        缩略图回退到 run 自己的初始帧（frames/step_000_initial.jpg）。
        """
        assert STATE is not None
        resolver = STATE.resolver
        root = self._resolve_root(query)
        run_ids = list(resolver.list_runs(root)) if root else []
        run_id_set = set(run_ids)

        images = []
        covered_task_ids = set()
        for img in resolver.list_input_images():
            task_id = resolver.task_id_from_image_stem(img.stem)
            covered_task_ids.add(task_id)
            has_run = task_id in run_id_set
            status = "unstarted"
            if has_run:
                summary = projection.run_summary(resolver, root, task_id)
                status = summary.get("status", "unknown")
            images.append({
                "file_name": img.name,
                "stem": img.stem,
                "task_id": task_id,
                "url": f"/api/file?path={quote(str(img))}",
                "status": status,
                "has_run": has_run,
                "source": "input",
            })

        # 并入没有对应输入图的孤儿 run
        for task_id in run_ids:
            if task_id in covered_task_ids:
                continue
            summary = projection.run_summary(resolver, root, task_id)
            run_dir = resolver.run_dir(root, task_id)
            initial = resolver.artifacts(run_dir).initial_frame()
            thumb = f"/api/file?path={quote(str(initial))}" if initial.is_file() else None
            images.append({
                "file_name": task_id,
                "stem": task_id,
                "task_id": task_id,
                "url": thumb,
                "status": summary.get("status", "unknown"),
                "has_run": True,
                "source": "run",
            })

        # 排序：有 run 的排前（运行中/完成/中止更值得关注），其次待处理
        images.sort(key=lambda it: (0 if it["has_run"] else 1, it["task_id"]))
        return {
            "root": root.key if root else None,
            "count": len(images),
            "images": images,
        }

    def _runtime_metrics(self) -> dict:
        assert STATE is not None
        project_cfg = STATE.config.get("project", {})
        concurrency = project_cfg.get("concurrency", {})
        metrics_path = concurrency.get("runtime_metrics_file")
        if metrics_path:
            path = Path(metrics_path)
        else:
            path = Path(project_cfg["paths"]["output_dir"]) / "_runtime" / "runtime_metrics.json"
        if path.is_file():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                payload.setdefault("available", True)
                return payload
            except Exception:
                pass

        resources = []
        for name, cfg in (concurrency.get("resources", {}) or {}).items():
            resources.append({
                "name": name,
                "max_inflight": int(cfg.get("max_inflight", 0) or 0),
                "requests_per_minute": int(cfg.get("requests_per_minute", 0) or 0),
                "current_inflight": 0,
                "recent_requests_60s": 0,
                "recent_retries_60s": 0,
                "recent_429_60s": 0,
                "avg_retry_delay_seconds_60s": 0.0,
            })
        session_cfg = concurrency.get("session", {}) or {}
        return {
            "available": False,
            "generated_at": None,
            "cases": {
                "max_cases": int(concurrency.get("max_cases", 1) or 1),
                "batch_total_cases": 0,
                "running_cases": 0,
                "queued_cases": 0,
                "completed_cases": 0,
                "failed_cases": 0,
            },
            "session": {
                "pool_connections": int(session_cfg.get("pool_connections", 0) or 0),
                "pool_maxsize": int(session_cfg.get("pool_maxsize", 0) or 0),
                "pool_block": bool(session_cfg.get("pool_block", True)),
                "current_http_inflight": 0,
            },
            "summary": {
                "recent_requests_60s": 0,
                "recent_429_60s": 0,
                "avg_retry_delay_seconds_60s": 0.0,
            },
            "resources": resources,
        }

    def _runs(self, query: dict) -> dict:
        assert STATE is not None
        resolver = STATE.resolver
        root = self._resolve_root(query)
        if root is None:
            return {"root": None, "runs": []}
        runs = [projection.run_summary(resolver, root, task_id) for task_id in resolver.list_runs(root)]
        return {"root": root.key, "runs": runs}

    def _tree(self, task_id: str, query: dict) -> None:
        assert STATE is not None
        root = self._resolve_root(query)
        if root is None:
            self._json({"ok": False, "error": "no observe root"}, status=404)
            return
        self._json(decision_tree.build_tree(STATE.resolver, root, task_id))

    def _node(self, task_id: str, query: dict) -> None:
        assert STATE is not None
        root = self._resolve_root(query)
        if root is None:
            self._json({"ok": False, "error": "no observe root"}, status=404)
            return
        subtask_seq = int(_first(query, "subtask_seq") or 0)
        action = _first(query, "action") or ""
        ordinal = int(_first(query, "ordinal") or 1)
        self._json(node_detail.build_node_detail(
            STATE.resolver, root, task_id, subtask_seq, action, ordinal
        ))

    def _file(self, query: dict) -> None:
        assert STATE is not None
        raw = _first(query, "path") or ""
        resolved = media.resolve_safe_file(STATE.resolver, raw)
        if not resolved.ok or resolved.path is None:
            self._json({"error": resolved.error}, status=403 if "outside" in (resolved.error or "") else 404)
            return
        # 视频走 Range，其它直接读
        if resolved.content_type.startswith("video/"):
            self._serve_file_with_range(resolved.path, resolved.content_type)
        else:
            self._static(resolved.path, resolved.content_type)

    def log_message(self, fmt: str, *args) -> None:  # 降噪
        return


def _first(query: dict, key: str) -> str | None:
    values = query.get(key)
    if not values:
        return None
    return unquote(values[0])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Agent 运行可视化 Dashboard 服务")
    parser.add_argument("--config", default=str(DASHBOARD_DIR / "config" / "dashboard.yaml"),
                        help="dashboard 配置文件路径")
    parser.add_argument("--host", default=None, help="覆盖监听地址")
    parser.add_argument("--port", type=int, default=None, help="覆盖监听端口")
    return parser


def main() -> None:
    global STATE
    args = build_parser().parse_args()
    STATE = DashboardState(Path(args.config))

    server_cfg = STATE.config.get("server", {})
    host = args.host or server_cfg.get("host", "127.0.0.1")
    port = args.port or int(server_cfg.get("port", 8770))

    roots = STATE.resolver.discover_roots()
    print(f"[dashboard] project_root = {PROJECT_ROOT}")
    print(f"[dashboard] discovered observe roots: {[r.key for r in roots] or '(none)'}")
    print(f"[dashboard] serving on http://{host}:{port}")

    httpd = ThreadingHTTPServer((host, port), Handler)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[dashboard] shutting down")
        httpd.shutdown()


if __name__ == "__main__":
    main()
