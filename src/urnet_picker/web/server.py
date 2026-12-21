"""Local-only dashboard server: 127.0.0.1 + one-time token cookie + Host/Origin checks."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from .. import __version__, exporter, gates, scanner
from ..criteria import (
    CriteriaError, PRESETS, criteria_checklist, criteria_for_target, criteria_from_yaml,
    default_criteria, dump_criteria, normalize_criteria, summarize,
)
from ..demo import demo_lock, seed_demo, simulate_retest
from ..keys import KeyVault
from ..paths import BusyError, OperationLock, ensure_home, log, now_iso
from ..store import Store

STATIC_DIR = Path(__file__).resolve().parent / "static"
JOB_KEEP = 30


class App:
    def __init__(self, home: Optional[Path] = None, demo: bool = False):
        self.demo = bool(demo)
        if demo:
            tmp = Path(tempfile.mkdtemp(prefix="urnet-picker-demo-"))
            self.home = ensure_home(tmp)
        else:
            self.home = ensure_home(home)
        self.store = Store(self.home)
        self.vault = KeyVault(self.home)
        if demo:
            seed_demo(self.store, self.vault)
        if not self.store.get_criteria("default"):
            self.store.save_criteria("default", dump_criteria(default_criteria("pragmatic", "us")))
        self.token = secrets.token_urlsafe(24)
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.jobs_lock = threading.Lock()
        self.job_seq = 0
        self.started_at = now_iso()

    # ---- criteria helpers ------------------------------------------------
    def base_criteria(self) -> Dict[str, Any]:
        row = self.store.get_criteria("default")
        if not row:
            return default_criteria("pragmatic", "us")
        return normalize_criteria(__import__("yaml").safe_load(row["content"]) or {})

    def criteria_for(self, target: Optional[str]) -> Dict[str, Any]:
        base = self.base_criteria()
        return criteria_for_target(base, target) if target else base

    # ---- jobs --------------------------------------------------------------
    def start_job(self, action: str, fn: Callable[[Callable[[str], None]], Any]) -> Dict[str, Any]:
        lock = OperationLock(self.home, "operation")
        lock.acquire()  # raises BusyError if another operation is running
        with self.jobs_lock:
            for k, j in list(self.jobs.items()):
                if j["status"] in ("done", "error") and len(self.jobs) > JOB_KEEP:
                    self.jobs.pop(k, None)
            self.job_seq += 1
            jid = f"job-{uuid.uuid4().hex[:8]}"
            job: Dict[str, Any] = {
                "id": jid, "action": action, "status": "running", "logs": [], "result": None,
                "error": None, "created_at": now_iso(), "finished_at": None,
            }
            self.jobs[jid] = job

        def emit(line: str) -> None:
            with self.jobs_lock:
                job["logs"].append(line)
                if len(job["logs"]) > 400:
                    job["logs"] = job["logs"][-400:]

        def worker() -> None:
            try:
                result = fn(emit)
                if result is not None:
                    job["result"] = result
                job["status"] = "done"
            except Exception as exc:  # noqa: BLE001
                code = getattr(exc, "code", None) or type(exc).__name__
                job["error"] = {"code": code, "message": str(exc), "data": getattr(exc, "data", None)}
                job["status"] = "error"
                if not isinstance(exc, (scanner.ScanError, BusyError, CriteriaError)):
                    emit("内部错误：" + traceback.format_exc(limit=3).strip().splitlines()[-1])
            finally:
                job["finished_at"] = now_iso()
                lock.release()

        threading.Thread(target=worker, daemon=True, name=f"job-{action}").start()
        return job

    def job_snapshot(self, jid: str) -> Optional[Dict[str, Any]]:
        with self.jobs_lock:
            j = self.jobs.get(jid)
            return json.loads(json.dumps(j)) if j else None

    def any_job_running(self) -> bool:
        with self.jobs_lock:
            return any(j["status"] == "running" for j in self.jobs.values())

    # ---- job implementations -----------------------------------------------
    def job_retest(self, emit: Callable[[str], None], params: Optional[Dict[str, Any]] = None):
        params = params or {}
        crit = self.base_criteria()
        account = str(params.get("account") or "").strip()
        if self.demo:
            emit("演示模式：本地模拟复测，不发送网络请求…")
            return simulate_retest(self.store, emit)
        emit("开始复测（使用当前凭据，不重建会话）…")
        node_ids = None
        if account:
            n = self.store.get_node(account)
            node_ids = [n["id"]] if n else []
            if not node_ids:
                raise scanner.ScanError(f"账号 {account} 没有现役节点", code="bad_request")
        results = scanner.retest_nodes(self.store, crit, node_ids=node_ids)
        for r in results:
            status = "存活" if r.get("alive") else ("掉线" if r.get("alive") is False else "未知")
            sp = f"{r['speed_mbps']:.2f} Mbps" if isinstance(r.get("speed_mbps"), (int, float)) else "—"
            emit(f"{r.get('name')} · {status} · {sp}")
        return {"tested": len(results), "alive": sum(1 for r in results if r.get("alive"))}

    def job_scan(self, emit: Callable[[str], None], params: Dict[str, Any]):
        if self.demo:
            raise scanner.ScanError("演示模式不执行真实扫描（不会使用演示密钥联网）。请用自己的密钥运行 `urnet scan`。", code="demo")
        account = str(params.get("account") or "").strip()
        if not account:
            raise scanner.ScanError("缺少账号", code="bad_request")
        crit = self.criteria_for(params.get("target") or None)
        budget = int(params.get("budget") or 50)
        emit(f"扫描目标 {summarize(crit)['target_text']} · 账号 {account} · 预算 {budget} 个候选")

        def prog(p: Dict[str, Any]) -> None:
            rec = p["record"]
            st = rec.get("stage")
            if st == "qualified":
                desc = f"合格 · {rec.get('speed_median')} Mbps · IPP {rec.get('ippure_score')}"
            else:
                rs = rec.get("reasons") or []
                desc = str(st) + (" · " + "; ".join(gates.describe_reason(r) for r in rs[:2]) if rs else "")
            emit(f"[{p['idx']}/{p['total']}] {rec.get('exit_ip') or rec.get('provider_cid')}  {desc}  (累计合格 {p['qualified_found']})")

        res = scanner.scan(self.store, self.vault, crit, account, budget=budget, force=bool(params.get("force")), on_progress=prog)
        emit(f"扫描结束：试 {res['tested']} 个，合格 {res['qualified']} 个（{res['stop_reason']}）")
        return res

    def job_lock(self, emit: Callable[[str], None], params: Dict[str, Any]):
        account = str(params.get("account") or "").strip()
        ref = str(params.get("ref") or "").strip()
        if not account or not ref:
            raise scanner.ScanError("缺少账号或候选", code="bad_request")
        if self.demo:
            emit(f"演示模式：锁定 {ref} → 账号 {account}")
            res = demo_lock(self.store, account, ref, force=bool(params.get("force")))
            emit(f"完成：{res['node'].get('name')}（{res['node'].get('exit_ip')}）")
            return {"node": {k: v for k, v in (res.get("node") or {}).items() if k not in ("server", "port")}, "old": res.get("old")}
        crit = self.criteria_for(params.get("target") or None)
        emit(f"锁定候选 {ref} → 账号 {account}，重建会话并完整复验…")
        res = scanner.lock(self.store, self.vault, crit, account, ref, force=bool(params.get("force")), on_progress=emit)
        node = res["node"]
        emit(f"完成：{node.get('name')}（{node.get('exit_ip')}）· 基线 {node.get('baseline_mbps')} Mbps")
        return {"node": {k: v for k, v in node.items() if k not in ("server", "port")}, "old": res.get("old")}

    def job_swap(self, emit: Callable[[str], None], params: Dict[str, Any]):
        account = str(params.get("account") or "").strip()
        if not account:
            raise scanner.ScanError("缺少账号", code="bad_request")
        node = self.store.get_node(account)
        target = params.get("target") or ((node or {}).get("target"))
        if self.demo:
            crit = self.criteria_for(target)
            backups = self.store.qualified_backups(scanner.target_id(crit), exclude_cids={node.get("provider_cid")} if node else set(),
                                                    exclude_ips={node.get("exit_ip")} if node else set(), limit=1)
            if not backups:
                raise scanner.SwapError("演示数据里没有可换的备选", code="swap_failed")
            res = demo_lock(self.store, account, backups[0]["provider_cid"], force=True)
            emit(f"演示换锁：{res['node'].get('name')}（{res['node'].get('exit_ip')}）")
            return {"node": {k: v for k, v in (res.get("node") or {}).items() if k not in ("server", "port")}, "old": res.get("old")}
        emit(f"按合格备选队列为账号 {account} 换锁…")
        crit = self.criteria_for(target)
        res = scanner.swap(self.store, self.vault, crit, account, force=bool(params.get("force")), on_progress=emit)
        emit(f"完成：{res['node'].get('name')}（{res['node'].get('exit_ip')}）")
        return {"node": {k: v for k, v in res["node"].items() if k not in ("server", "port")}, "old": res.get("old")}

    def start_action(self, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        runners = {
            "retest": lambda emit: self.job_retest(emit, params),
            "scan": lambda emit: self.job_scan(emit, params),
            "lock": lambda emit: self.job_lock(emit, params),
            "swap": lambda emit: self.job_swap(emit, params),
        }
        if action not in runners:
            raise scanner.ScanError(f"未知操作：{action}", code="bad_request")
        return self.start_job(action, runners[action])


class Handler(BaseHTTPRequestHandler):
    server_version = "urnet-picker"
    sys_version = ""
    app: App = None  # type: ignore
    port: int = 8765

    # ---- plumbing ----------------------------------------------------------
    def log_message(self, fmt: str, *args: Any) -> None:  # quiet by default
        if os.environ.get("URNET_WEB_DEBUG"):
            super().log_message(fmt, *args)

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        allowed = {f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"127.0.0.1", "localhost"}
        if self.port != 80:
            allowed.add("127.0.0.1")
            allowed.add("localhost")
        return host in allowed or host.startswith(f"127.0.0.1:") or host.startswith("localhost:")

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        allowed = {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"}
        return origin.rstrip("/") in allowed

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie")
        if not raw:
            return ""
        c = SimpleCookie()
        try:
            c.load(raw)
        except Exception:
            return ""
        m = c.get("urnet_session")
        return m.value if m else ""

    def _authorized(self) -> bool:
        tok = self._cookie_token()
        return bool(tok) and hmac.compare_digest(tok, self.app.token)

    def _security_headers(self, html: bool = False) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        if html:
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            )

    def _send(self, status: int, body: bytes, content_type: str = "application/json; charset=utf-8", extra: Optional[Dict[str, str]] = None, html: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers(html=html)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def _json(self, status: int, obj: Any, extra: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, extra=extra)

    def _error(self, status: int, message: str, code: str = "error", data: Any = None) -> None:
        self._json(status, {"ok": False, "error": {"code": code, "message": message, "data": data}})

    def _read_json(self) -> Dict[str, Any]:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > 128 * 1024:
            raise ValueError("请求体过大")
        raw = self.rfile.read(n) if n else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("请求体不是合法 JSON")
        if not isinstance(obj, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return obj

    # ---- GET ----------------------------------------------------------------
    def do_GET(self) -> None:
        if not self._host_ok():
            return self._error(400, "Host 不被允许")
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        q = parse_qs(parsed.query)

        if path == "/":
            tok = (q.get("token") or [""])[0]
            if tok and hmac.compare_digest(tok, self.app.token):
                cookie = f"urnet_session={self.app.token}; HttpOnly; SameSite=Strict; Path=/"
                extra = {"Set-Cookie": cookie, "Location": "/"}
                return self._send(302, b"", "text/plain", extra=extra)
            if not self._authorized():
                html = (
                    "<!doctype html><meta charset='utf-8'><title>urnet-picker</title>"
                    "<body style='font-family:system-ui;max-width:520px;margin:80px auto;padding:0 20px;line-height:1.7'>"
                    "<h2>需要访问令牌</h2><p>请在启动看板的终端里复制完整地址（带 <code>?token=…</code>）打开。</p>"
                    "<p style='color:#666'>看板只监听 127.0.0.1；每次启动令牌都会重新生成。</p></body>"
                )
                return self._send(403, html.encode("utf-8"), "text/html; charset=utf-8", html=True)
            return self._serve_static("index.html", html=True)

        if path.startswith("/static/"):
            if not self._authorized():
                return self._error(401, "未授权")
            return self._serve_static(path[len("/static/"):])

        if path.startswith("/api/"):
            if not self._authorized():
                return self._error(401, "未授权：请用启动时打印的地址打开看板")
            try:
                return self._api_get(path, q)
            except BusyError as exc:
                return self._error(409, str(exc), "busy")
            except scanner.ScanError as exc:
                return self._error(self._status_for(exc), str(exc), getattr(exc, "code", "error"), getattr(exc, "data", None))
            except Exception as exc:  # noqa: BLE001
                return self._error(500, f"内部错误：{type(exc).__name__}: {exc}", "internal")

        return self._error(404, "未找到")

    def _status_for(self, exc: Exception) -> int:
        code = getattr(exc, "code", "")
        if code in ("account_locked", "need_confirm", "busy"):
            return 409
        if code == "candidate_not_found":
            return 404
        if code in ("lock_failed", "swap_failed"):
            return 422
        if code == "bad_request":
            return 400
        return 400

    def _serve_static(self, rel: str, html: bool = False) -> None:
        if "/" in rel or "\\" in rel or ".." in rel or not rel:
            return self._error(404, "未找到")
        fp = STATIC_DIR / rel
        if not fp.exists() or not fp.is_file():
            return self._error(404, "未找到")
        ctype = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8"}.get(fp.suffix, "application/octet-stream")
        return self._send(200, fp.read_bytes(), ctype, html=html or fp.suffix == ".html")

    def _api_get(self, path: str, q: Dict[str, List[str]]) -> None:
        app = self.app
        if path == "/api/overview":
            ov = exporter.build_overview(app.store, app.vault)
            ov["busy"] = (app.home / "operation.lock").exists() or app.any_job_running()
            ov["demo"] = app.demo
            return self._json(200, ov)

        if path == "/api/candidates":
            target = (q.get("target") or [""])[0] or None
            account = (q.get("account") or [""])[0] or None
            scope = (q.get("scope") or ["all"])[0]
            rows = app.store.list_sweeps(target=target, account=account, qualified=True if scope == "qualified" else None, limit=500)
            if scope == "qualified":
                rows.sort(key=lambda x: (x.get("speed_median") is None, -(x.get("speed_median") or 0)))
            nodes = app.store.list_nodes()
            locked_cids = {n.get("provider_cid") for n in nodes if n.get("provider_cid")}
            for r in rows:
                r["is_current"] = r.get("provider_cid") in locked_cids
            stages = app.store.stage_counts(target)
            return self._json(200, {"items": rows, "stages": stages, "total": len(rows)})

        if path == "/api/measurements":
            try:
                nid = int((q.get("node_id") or ["0"])[0])
            except ValueError:
                return self._error(400, "node_id 无效", "bad_request")
            node = app.store.get_node_by_id(nid)
            if not node:
                return self._error(404, "节点不存在", "not_found")
            latest = app.store.latest_measurement(nid)
            view = exporter.node_view(node, latest)
            meas = app.store.measurements(nid, limit=60)
            sweeps = [s for s in app.store.list_sweeps(qualified=True, limit=1000) if s.get("provider_cid") == node.get("provider_cid")]
            return self._json(200, {"node": view, "measurements": meas, "sweeps": sweeps[:3]})

        if path.startswith("/api/jobs/"):
            jid = path.split("/", 3)[-1]
            snap = app.job_snapshot(jid)
            if not snap:
                return self._error(404, "任务不存在", "not_found")
            return self._json(200, snap)

        if path == "/api/export/clash":
            try:
                res = exporter.export_clash(app.store)
            except Exception as exc:
                return self._error(400, str(exc), "export_failed")
            text = Path(res["path"]).read_text(encoding="utf-8")
            return self._send(200, text.encode("utf-8"), "text/yaml; charset=utf-8",
                              extra={"Content-Disposition": 'attachment; filename="urnet-clash.yaml"'})
        if path == "/api/export/report":
            text = exporter.markdown_report(app.store)
            return self._send(200, text.encode("utf-8"), "text/markdown; charset=utf-8",
                              extra={"Content-Disposition": 'attachment; filename="urnet-report.md"'})

        if path == "/api/criteria":
            c = app.base_criteria()
            presets = {}
            for k, v in PRESETS.items():
                presets[k] = {
                    "label": v["label"], "description": v["description"],
                    "defaults": {"hard": v["hard"], "prefer": v["prefer"], "strategy": v["strategy"]},
                }
            return self._json(200, {
                "yaml": dump_criteria(c), "summary": summarize(c), "checklist": criteria_checklist(c),
                "data": c, "presets": presets,
            })

        return self._error(404, "接口不存在", "not_found")

    # ---- POST / PUT -----------------------------------------------------------
    def do_POST(self) -> None:
        self._mutate("POST")

    def do_PUT(self) -> None:
        self._mutate("PUT")

    def _mutate(self, method: str) -> None:
        if not self._host_ok():
            return self._error(400, "Host 不被允许")
        if not self._origin_ok():
            return self._error(403, "Origin 不被允许")
        if not self._authorized():
            return self._error(401, "未授权：请用启动时打印的地址打开看板")
        try:
            body = self._read_json()
        except ValueError as exc:
            return self._error(400, str(exc), "bad_request")
        path = urlparse(self.path).path
        app = self.app
        try:
            if method == "POST" and path == "/api/keys/import":
                text = str(body.get("text") or "")
                res = app.vault.import_text(text)
                for n in res["added"] + res["updated"]:
                    app.store.upsert_account(n)
                return self._json(200, {"ok": True, **res})

            if method == "POST" and path == "/api/keys/delete":
                name = str(body.get("name") or "")
                ok = app.vault.remove(name)
                return self._json(200, {"ok": ok, "name": name})

            if method == "PUT" and path == "/api/criteria":
                if isinstance(body.get("data"), dict):
                    c = normalize_criteria(body["data"])
                else:
                    c = criteria_from_yaml(str(body.get("yaml") or ""))
                app.store.save_criteria("default", dump_criteria(c))
                app.store.add_event("criteria", "筛选条件已更新", f"{summarize(c)['target_text']} · {summarize(c)['preset_label']} · 测速 ≥{c['hard']['speed_min_mbps']} Mbps")
                return self._json(200, {"ok": True, "summary": summarize(c), "checklist": criteria_checklist(c), "yaml": dump_criteria(c)})

            if method == "POST" and path == "/api/jobs":
                action = str(body.get("action") or "")
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                job = app.start_action(action, params)
                return self._json(200, {"ok": True, "job": job})

            return self._error(404, "接口不存在", "not_found")
        except CriteriaError as exc:
            return self._error(400, str(exc), "criteria_error")
        except BusyError as exc:
            return self._error(409, str(exc), "busy")
        except scanner.ScanError as exc:
            return self._error(self._status_for(exc), str(exc), getattr(exc, "code", "error"), getattr(exc, "data", None))
        except Exception as exc:  # noqa: BLE001
            return self._error(500, f"内部错误：{type(exc).__name__}: {exc}", "internal")


def make_server(home: Optional[Path], port: int, demo: bool) -> Tuple[ThreadingHTTPServer, App]:
    app = App(home=home, demo=demo)
    handler = type("BoundHandler", (Handler,), {"app": app, "port": port})
    ThreadingHTTPServer.allow_reuse_address = True
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    actual_port = int(httpd.server_address[1])
    handler.port = actual_port
    return httpd, app


def run_server(home: Optional[Path] = None, port: int = 8765, demo: bool = False, open_browser: bool = True) -> None:
    try:
        httpd, app = make_server(home, port, demo)
    except OSError as exc:
        print(f"无法监听 127.0.0.1:{port}：{exc}。换一个端口：urnet web --port {port + 1}", flush=True)
        raise SystemExit(1)
    url = f"http://127.0.0.1:{port}/?token={app.token}"
    mode = "演示数据" if demo else "本地数据"
    print("", flush=True)
    print(f"  urnet-picker {__version__} · 本地看板（{mode}）", flush=True)
    print(f"  打开: {url}", flush=True)
    print("", flush=True)
    print(f"  仅监听 127.0.0.1:{port} · 数据目录 {app.home}", flush=True)
    print("  令牌仅在本次启动有效；按 Ctrl+C 停止。", flush=True)
    print("", flush=True)
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\n已停止看板。", flush=True)
    finally:
        httpd.server_close()
