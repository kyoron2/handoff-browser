"""Localhost HTTP API + static UI server for Google Account Hub."""

from __future__ import annotations

import csv
import html
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from hub import __version__
from hub.dpapi import copy_secret_to_clipboard
from hub.flclash import (
    build_multiport_assignments,
    check_flclash_port,
    generate_flclash_multiport_js,
    generate_flclash_multiport_yaml,
    generate_flclash_override_js,
    generate_flclash_yaml_rules,
    probe_proxy_exit_ip,
)
from hub.launcher import (
    BrowserLauncher,
    ProxyUnreachableError,
    build_agent_snippets,
    build_shortcut_ps_script,
    detect_browsers,
    detect_local_proxy,
)
from hub.mcp_proxy import get_playwright_runtime_status, warmup_playwright_mcp
from hub.playbooks import PlaybookStore
from hub.proxy import (
    redact_proxy_url,
    sanitize_account_proxy_fields,
    test_proxy_connectivity,
    validate_proxy_url,
)
from hub.router import (
    is_router_registered,
    launch_test_picker,
    open_windows_default_apps,
    register_as_browser,
    unregister_as_browser,
)
import hub.store as _store_mod
from hub.store import (
    BASE_DIR,
    RESOURCE_DIR,
    VaultStore,
    default_data_dir_for_base,
    read_user_config,
    scan_legacy_data_candidates,
    set_configured_data_dir,
)
from hub.totp import generate_totp
from hub.updater import UpdateManager

WEB_DIR = RESOURCE_DIR / "web"


def _csv_safe_cell(val: Any) -> str:
    """Neutralize spreadsheet formula injection (=, +, -, @, tab, CR) in exported CSV cells."""
    text = str(val if val is not None else "")
    stripped = text.lstrip(" ")
    if stripped and stripped[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _probe_proxy_tcp(raw_proxy: str, timeout: float = 3.0) -> dict[str, Any]:
    """Measure TCP handshake reachability and latency without leaking credentials."""
    safe_proxy = redact_proxy_url(raw_proxy)
    p_url = urlparse(raw_proxy)
    host = (p_url.hostname or "").strip()
    scheme_low = (p_url.scheme or "").lower()
    port_num = p_url.port or (1080 if scheme_low.startswith("socks") else 8080)
    if not host or not (1 <= port_num <= 65535):
        return {
            "mode": "proxy",
            "reachable": False,
            "latency_ms": 0.0,
            "proxy_display": safe_proxy,
            "error": "代理地址格式无效",
        }
    t0 = time.perf_counter()
    reachable = False
    err_msg = ""
    try:
        with socket.create_connection((host, port_num), timeout=timeout):
            reachable = True
    except OSError as exc:
        err_msg = redact_proxy_url(str(exc)) or "代理不可达"
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1) if reachable else 0.0
    return {
        "mode": "proxy",
        "reachable": reachable,
        "latency_ms": latency_ms,
        "proxy_display": safe_proxy,
        "error": err_msg,
    }


def _send_attachment(
    handler: BaseHTTPRequestHandler,
    data: bytes,
    content_type: str,
    filename: str,
) -> None:
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Content-Disposition", f'attachment; filename="{filename}"')
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(data)
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18420
MAX_JSON_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB cap for JSON POST/PUT request bodies
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_HEAD_TAG_RE = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)


class PayloadTooLargeError(ValueError):
    """Raised when an HTTP JSON request body exceeds MAX_JSON_BODY_BYTES."""


def _inject_handoff_token(html_text: str, token: str) -> str:
    """Inject the per-session API token into index.html's <head>."""
    meta = f'\n  <meta name="handoff-token" content="{html.escape(token, quote=True)}" />'
    m = _HEAD_TAG_RE.search(html_text)
    if m:
        return html_text[: m.end()] + meta + html_text[m.end() :]
    return meta + "\n" + html_text

_STATIC_MIME_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".map": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}


def _guess_mime_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in _STATIC_MIME_TYPES:
        return _STATIC_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def _resolve_static_file(url_path: str) -> tuple[Path | None, bool]:
    """Resolve a URL path safely inside WEB_DIR. Returns (path_or_none, is_forbidden)."""
    decoded = unquote(url_path)
    if "\x00" in decoded or "\\" in decoded:
        return None, True

    rel = "index.html" if decoded in ("", "/") else decoded.lstrip("/")
    web_root = WEB_DIR.resolve()
    try:
        candidate = (web_root / rel).resolve()
    except OSError:
        return None, True

    if not candidate.is_relative_to(web_root):
        return None, True
    if candidate.is_file():
        return candidate, False
    return None, False


def _startup_shortcut_path() -> Path:
    return Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Handoff.lnk"))


def _legacy_startup_shortcut_path() -> Path:
    return Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\GoogleAccountHub.lnk"))


def is_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    return _startup_shortcut_path().exists() or _legacy_startup_shortcut_path().exists()


def set_autostart(enabled: bool) -> bool:
    if sys.platform != "win32":
        raise RuntimeError("开机自启快捷方式目前仅支持 Windows")
    lnk = _startup_shortcut_path()
    legacy = _legacy_startup_shortcut_path()
    if not enabled:
        for p in (lnk, legacy):
            if p.exists():
                p.unlink()
        return False

    if legacy.exists():
        legacy.unlink()
    ico = WEB_DIR / "app.ico"
    if getattr(sys, "frozen", False):
        target_path = str(Path(sys.executable).resolve())
        arguments = "--start-minimized"
    else:
        vbs = BASE_DIR / "start_silent.vbs"
        target_path = "wscript.exe"
        arguments = f'"{vbs}"'
    ps_script = build_shortcut_ps_script(
        lnk_path=str(lnk),
        target_path=target_path,
        arguments=arguments,
        working_directory=str(BASE_DIR),
        icon_location=str(ico),
        description="Handoff — Isolated Browser & Agent Bridge",
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=_CREATE_NO_WINDOW,
    )
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "设置开机自启失败")
    return True


def _pick_folder_fallback(initial_dir: str = "") -> str:
    """Open a native folder picker dialog on Windows when running without a WebView2 window."""
    if sys.platform != "win32":
        return ""
    init_escaped = (initial_dir or "").replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$d.Description = 'Select Handoff Data Directory'; "
        "$d.ShowNewFolderButton = $true; "
        + (f"if (Test-Path '{init_escaped}') {{ $d.SelectedPath = '{init_escaped}' }}; " if init_escaped else "")
        + "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=_CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            return (res.stdout or "").strip()
    except Exception:
        pass
    return ""


def _migrate_data_dir_contents(src_dir: Path, dst_dir: Path) -> bool:
    """Copy vault.db, profiles/, and playbooks/ into an empty target data directory (never overwrites existing vault)."""
    src = src_dir.resolve()
    dst = dst_dir.resolve()
    if src == dst or (dst / "vault.db").exists():
        return False
    if dst.is_relative_to(src):
        raise ValueError("新目录不能放在当前数据目录内部，请换一个独立目录")
    copied_any = False
    dst.mkdir(parents=True, exist_ok=True)
    src_db = src / "vault.db"
    if src_db.is_file():
        shutil.copy2(src_db, dst / "vault.db")
        copied_any = True
    for folder_name in ("profiles", "playbooks"):
        src_sub = src / folder_name
        dst_sub = dst / folder_name
        if src_sub.is_dir() and any(src_sub.iterdir()) and not dst_sub.exists():
            shutil.copytree(src_sub, dst_sub)
            copied_any = True
    return copied_any


def make_handler(
    store: VaultStore,
    launcher: BrowserLauncher,
    on_accounts_changed: Any = None,
    on_show_window: Any = None,
    on_pick_folder: Any = None,
    on_quit: Any = None,
    playbooks: PlaybookStore | None = None,
    api_token: str | None = None,
):
    pb_store = playbooks or PlaybookStore()
    updater = UpdateManager(on_quit=on_quit)
    token = api_token if api_token is not None else secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_security_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")

        def _send_json(self, data: Any, status: int = 200) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, path: Path, content_type: str) -> None:
            if not path.exists() or not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            raw = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-cache")
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _send_index_html(self, path: Path) -> None:
            if not path.exists() or not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            text = path.read_text(encoding="utf-8")
            raw = _inject_handoff_token(text, token).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _check_host_and_origin(self) -> bool:
            """Reject DNS-rebinding (non-localhost Host) and cross-origin requests."""
            port = int(getattr(self.server, "server_port", DEFAULT_PORT))
            host_hdr = (self.headers.get("Host") or "").strip().lower()
            allowed_hosts = {
                f"127.0.0.1:{port}",
                f"localhost:{port}",
                "127.0.0.1",
                "localhost",
            }
            if host_hdr not in allowed_hosts:
                self._send_json({"error": "Forbidden: invalid Host header"}, status=403)
                return False

            origin_hdr = (self.headers.get("Origin") or "").strip()
            if origin_hdr:
                allowed_origins = {
                    f"http://127.0.0.1:{port}",
                    f"http://localhost:{port}",
                }
                if port == 80:
                    allowed_origins.update({"http://127.0.0.1", "http://localhost"})
                if origin_hdr.lower() not in allowed_origins:
                    self._send_json({"error": "Forbidden: invalid Origin header"}, status=403)
                    return False
            return True

        def _check_api_auth(self) -> bool:
            provided = (self.headers.get("X-Handoff-Token") or "").strip()
            if not provided or not secrets.compare_digest(provided, token):
                self._send_json({"error": "Forbidden: invalid or missing X-Handoff-Token"}, status=403)
                return False
            return True

        def _check_json_content_type(self) -> bool:
            raw_len = (self.headers.get("Content-Length") or "0").strip()
            try:
                length = int(raw_len or "0")
            except ValueError:
                self._send_json({"error": "Invalid Content-Length"}, status=400)
                return False
            if length < 0:
                self._send_json({"error": "Invalid Content-Length"}, status=400)
                return False
            if length > MAX_JSON_BODY_BYTES:
                self._send_json(
                    {"error": f"Payload Too Large: JSON body exceeds {MAX_JSON_BODY_BYTES} bytes"},
                    status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                )
                return False
            has_body = length > 0 or bool(self.headers.get("Transfer-Encoding"))
            if has_body:
                ctype = (self.headers.get("Content-Type") or "").strip().lower()
                if not ctype.startswith("application/json"):
                    self._send_json(
                        {"error": "Unsupported Media Type: expected application/json"},
                        status=HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    )
                    return False
            return True

        def _read_json(self) -> dict[str, Any]:
            raw_len = (self.headers.get("Content-Length") or "0").strip()
            try:
                length = int(raw_len or "0")
            except ValueError as exc:
                raise ValueError("Invalid Content-Length") from exc
            if length < 0:
                raise ValueError("Invalid Content-Length")
            if length > MAX_JSON_BODY_BYTES:
                raise PayloadTooLargeError(
                    f"Payload Too Large: JSON body exceeds {MAX_JSON_BODY_BYTES} bytes"
                )
            if length == 0:
                return {}
            body = self.rfile.read(length)
            if len(body) > MAX_JSON_BODY_BYTES:
                raise PayloadTooLargeError(
                    f"Payload Too Large: JSON body exceeds {MAX_JSON_BODY_BYTES} bytes"
                )
            parsed = json.loads(body.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return parsed

        def do_GET(self) -> None:
            if not self._check_host_and_origin():
                return
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self._send_json(
                    {
                        "app": "handoff",
                        "version": __version__,
                        "exe_path": str(Path(sys.executable).resolve()),
                        "pid": os.getpid(),
                        "data_dir": str(store.db_path.parent.resolve()),
                    }
                )
                return

            if path.startswith("/api/") and not self._check_api_auth():
                return

            try:
                if path == "/api/state":
                    settings = store.get_settings()
                    sync_st = store.get_sync_status()
                    public_settings = {k: v for k, v in settings.items() if k != "sync_passphrase_enc"}
                    running = set(launcher.running_ids())
                    cdp_ports = launcher.running_cdp_ports()
                    active_leases = store.get_active_ai_leases()
                    raw_accounts = store.list_accounts()
                    accounts = []
                    for raw_acc in raw_accounts:
                        acc = sanitize_account_proxy_fields(raw_acc)
                        acc["running"] = acc["id"] in running
                        acc["size_mb"] = launcher.profile_size_mb(acc["id"])
                        cport = cdp_ports.get(acc["id"])
                        acc["cdp_port"] = cport
                        acc["cdp_http"] = f"http://127.0.0.1:{cport}" if cport else None
                        acc["ai_lease"] = active_leases.get(acc["id"])
                        acc_pbs = pb_store.list_for_account(acc["id"], account_url=acc.get("app_url", ""))
                        acc["playbooks_count"] = len(acc_pbs)
                        acc["playbook_names"] = [p["name"] for p in acc_pbs]
                        accounts.append(acc)
                    fl_host = (settings.get("flclash_host") or "").strip()
                    fl_port = (settings.get("flclash_port") or "").strip()
                    proxy_configured = bool(fl_host and fl_port)
                    fl_ok = check_flclash_port(fl_host, int(fl_port)) if proxy_configured else False
                    self._send_json(
                        {
                            "accounts": accounts,
                            "settings": public_settings,
                            "browsers": detect_browsers(),
                            "flclash_online": fl_ok,
                            "proxy_configured": proxy_configured,
                            "running_count": len(running),
                            "autostart": is_autostart_enabled(),
                            "router_registered": is_router_registered(),
                            "sync_configured": sync_st["sync_configured"],
                            "sync_has_passphrase": sync_st["sync_has_passphrase"],
                            "sync_last_at": sync_st["sync_last_at"],
                            "data_dir": str(store.db_path.parent.resolve()),
                            "default_data_dir": str(default_data_dir_for_base(BASE_DIR).resolve()),
                            "data_dir_custom": bool(read_user_config().get("data_dir")),
                            "data_dir_env_override": bool(os.environ.get("HANDOFF_DATA_DIR", "").strip()),
                            "version": __version__,
                            "frozen": bool(getattr(sys, "frozen", False)),
                            "mcp_runtime": get_playwright_runtime_status(),
                            "dpapi_mismatch": store.has_dpapi_mismatch(),
                            "legacy_candidates": (
                                scan_legacy_data_candidates(store.db_path.parent) if len(accounts) == 0 else []
                            ),
                        }
                    )
                    return

                if path == "/api/update/check":
                    settings = store.get_settings()
                    host = (settings.get("flclash_host") or "").strip()
                    port = (settings.get("flclash_port") or "").strip()
                    proxy_url = f"http://{host}:{port}" if host and port else ""
                    res = updater.check(proxy_url=proxy_url)
                    self._send_json(res)
                    return

                if path == "/api/update/status":
                    self._send_json({"ok": True, **updater.get_status()})
                    return

                if path == "/api/mcp/unified":
                    from hub.mcp_server import build_unified_mcp_snippets

                    snippets = build_unified_mcp_snippets()
                    self._send_json({"ok": True, **snippets})
                    return

                if path == "/api/flclash/rules":
                    settings = store.get_settings()
                    group = settings.get("flclash_group_name", "Google-固定节点")
                    node = settings.get("flclash_node_name", "美国-01")
                    accounts = store.list_accounts()
                    self._send_json(
                        {
                            "js": generate_flclash_override_js(group, node),
                            "yaml": generate_flclash_yaml_rules(group),
                            "multiport_js": generate_flclash_multiport_js(accounts),
                            "multiport_yaml": generate_flclash_multiport_yaml(accounts),
                            "assignments": build_multiport_assignments(accounts),
                        }
                    )
                    return

                if path == "/api/flclash/probe":
                    settings = store.get_settings()
                    fl_host = (settings.get("flclash_host") or "").strip()
                    fl_port = (settings.get("flclash_port") or "").strip()
                    if not fl_host or not fl_port:
                        self._send_json({"ok": False, "error": "当前为直连模式，未配置默认代理地址与端口"})
                        return
                    res = probe_proxy_exit_ip(fl_host, int(fl_port))
                    self._send_json(res)
                    return

                if path == "/api/playbooks/templates":
                    templates = [
                        {
                            "id": "pr-pre-release-check",
                            "name": "发版前 PR 核查",
                            "site": "github.com",
                            "scope": "all",
                            "description": "发版前按顺序核对 Pull Requests 状态、CI 绿灯与变更说明，不自动合并。",
                            "content": (
                                "## 目标\n在发版前核查目标仓库待合并 PR 与 CI 检查状态。\n\n"
                                "## 操作步骤\n"
                                "1. 打开仓库 Pull Requests 页面，筛选 `is:open`。\n"
                                "2. 逐条读取标题、CI 状态与最新评审意见，整理摘要清单。\n"
                                "3. 严禁自动点击 Merge 或 Close，输出核查结论交由人工确认。"
                            ),
                        },
                        {
                            "id": "social-post-human-confirm",
                            "name": "社媒发帖前人工确认",
                            "site": "general",
                            "scope": "all",
                            "description": "填写草稿并截图预览，最终发布按钮必须留给人工点击。",
                            "content": (
                                "## 目标\n在指定社媒或社区后台准备好图文草稿。\n\n"
                                "## 操作步骤\n"
                                "1. 进入创作后台，填入标题与正文草稿。\n"
                                "2. 检查排版、配图与可见范围，截取预览图汇报给用户。\n"
                                "3. 停留在「保存草稿」状态，严禁未经用户再次确认直接点击发布。"
                            ),
                        },
                        {
                            "id": "dashboard-readonly-patrol",
                            "name": "后台数据只读巡检",
                            "site": "general",
                            "scope": "all",
                            "description": "只读浏览后台核心指标与告警列表并汇总日报，不修改任何配置。",
                            "content": (
                                "## 目标\n定时巡检业务后台核心指标与异常告警。\n\n"
                                "## 操作步骤\n"
                                "1. 打开目标后台首页与监控告警页。\n"
                                "2. 仅使用页面快照与只读查看，提取关键指标、报错数与环比变化。\n"
                                "3. 严禁修改任何开关、权限或数据记录，完成后输出简明巡检摘要。"
                            ),
                        },
                    ]
                    self._send_json({"ok": True, "templates": templates})
                    return

                if path == "/api/playbooks":
                    from hub.playbooks import scan_playbook_risks

                    qs = parse_qs(parsed.query)
                    site_filter = (qs.get("site") or [""])[0].strip().lower()
                    q_filter = (qs.get("q") or [""])[0].strip().lower()
                    all_pbs = pb_store.list_all()
                    filtered: list[dict[str, Any]] = []
                    for pb in all_pbs:
                        if site_filter and site_filter not in str(pb.get("site") or "").lower() and site_filter != str(pb.get("bucket") or "").lower():
                            continue
                        if q_filter:
                            hay = f"{pb.get('name', '')} {pb.get('description', '')} {pb.get('site', '')} {pb.get('slug', '')}".lower()
                            if q_filter not in hay:
                                continue
                        risks = scan_playbook_risks(str(pb.get("content") or ""), str(pb.get("site") or "general"))
                        summary = {k: v for k, v in pb.items() if k != "content"}
                        summary["risk_warnings"] = risks
                        filtered.append(summary)
                    self._send_json({"ok": True, "playbooks": filtered, "total": len(filtered)})
                    return

                if path.startswith("/api/playbooks/"):
                    from hub.playbooks import scan_playbook_risks

                    pb_parts = path.strip("/").split("/")
                    if len(pb_parts) == 4 and pb_parts[0] == "api" and pb_parts[1] == "playbooks":
                        req_site = unquote(pb_parts[2])
                        req_slug = unquote(pb_parts[3])
                        pb = pb_store.get(req_site, req_slug)
                        if pb is None:
                            for cand in pb_store.list_all():
                                if cand.get("slug") == req_slug and (
                                    cand.get("bucket") == req_site or cand.get("site") == req_site
                                ):
                                    pb = cand
                                    break
                        if pb is None:
                            self._send_json({"error": "操作剧本不存在"}, status=404)
                            return
                        pb_out = dict(pb)
                        pb_out["risk_warnings"] = scan_playbook_risks(
                            str(pb.get("content") or ""), str(pb.get("site") or "general")
                        )
                        self._send_json({"ok": True, "playbook": pb_out})
                        return

                if path == "/api/ai-leases":
                    leases_map = store.get_active_ai_leases()
                    leases_list = list(leases_map.values())
                    self._send_json({"leases": leases_list, "total": len(leases_list)})
                    return

                if path == "/api/doctor":
                    from hub.cli import collect_doctor_report

                    srv_port = int(getattr(self.server, "server_port", 0) or 0)
                    report = collect_doctor_report(
                        store,
                        launcher=launcher,
                        port=srv_port,
                        probe_port=False,
                    )
                    self._send_json(report)
                    return

                if path == "/api/workspace-sets":
                    sets = store.list_workspace_sets()
                    self._send_json({"ok": True, "sets": sets, "total": len(sets)})
                    return

                if path == "/api/proxy-profiles":
                    profiles = store.list_proxy_profiles()
                    self._send_json({"ok": True, "profiles": profiles, "total": len(profiles)})
                    return

                if path == "/api/accounts/recent":
                    qs = parse_qs(parsed.query)
                    raw_days = (qs.get("days") or ["2"])[0]
                    try:
                        days_val = int(raw_days)
                    except ValueError:
                        days_val = 2
                    recent_data = store.get_recent_accounts(days=days_val)
                    self._send_json({"ok": True, **recent_data})
                    return

                if path == "/api/accounts/export-inventory":
                    qs = parse_qs(parsed.query)
                    fmt = (qs.get("format") or ["markdown"])[0].strip().lower()
                    if fmt not in {"markdown", "md", "json"}:
                        raise ValueError("format 仅支持 markdown 或 json")

                    profiles_by_id = {p["id"]: p for p in store.list_proxy_profiles(include_raw_url=False)}
                    raw_accounts = store.list_accounts()
                    inventory: list[dict[str, Any]] = []
                    for acc in raw_accounts:
                        prof_id = str(acc.get("proxy_profile_id") or "").strip()
                        if prof_id and prof_id in profiles_by_id:
                            proxy_disp = f"{profiles_by_id[prof_id]['name']} ({profiles_by_id[prof_id]['proxy_url_masked']})"
                        else:
                            raw_p = str(acc.get("proxy_url") or "").strip()
                            proxy_disp = "直连" if (not raw_p or raw_p.lower() == "direct") else redact_proxy_url(raw_p)

                        inventory.append({
                            "id": str(acc["id"]),
                            "label": str(acc.get("label") or ""),
                            "email": str(acc.get("email") or ""),
                            "browser": str(acc.get("browser") or "edge"),
                            "tags": list(acc.get("tags") or []),
                            "pinned": bool(acc.get("pinned")),
                            "proxy_display": proxy_disp,
                            "ai_readonly": bool(acc.get("ai_readonly")),
                            "ai_paused": bool(acc.get("ai_paused")),
                            "ai_allowed_domains": str(acc.get("ai_allowed_domains") or ""),
                            "quick_urls": list(acc.get("quick_urls") or []),
                            "open_count": int(acc.get("open_count") or 0),
                            "notes": redact_proxy_url(str(acc.get("notes") or "")),
                        })

                    stamp = datetime.now().strftime("%Y%m%d")
                    if fmt == "json":
                        payload = json.dumps(
                            {
                                "exported_at": datetime.now().isoformat(timespec="seconds"),
                                "sanitized": True,
                                "total": len(inventory),
                                "accounts": inventory,
                            },
                            ensure_ascii=False,
                            indent=2,
                        ).encode("utf-8")
                        _send_attachment(
                            self,
                            payload,
                            "application/json; charset=utf-8",
                            f"handoff-inventory-{stamp}.json",
                        )
                        return

                    md_lines = [
                        "# Handoff 独立窗口脱敏资产清单",
                        "",
                        f"> 导出时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} · 共 {len(inventory)} 个独立窗口（已脱敏，不含任何密码、TOTP 密钥、代理账密或 Cookie）",
                        "",
                        "| 独立窗口 | 邮箱 | 浏览器 | 代理 | 标签 | 置顶 | AI 护栏 | 使用次数 | 备注 |",
                        "| :--- | :--- | :---: | :--- | :--- | :---: | :--- | :---: | :--- |",
                    ]
                    for item in inventory:
                        guards: list[str] = []
                        if item["ai_paused"]:
                            guards.append("已暂停AI")
                        if item["ai_readonly"]:
                            guards.append("只读")
                        if item["ai_allowed_domains"]:
                            guards.append(f"域名:{item['ai_allowed_domains']}")
                        guard_str = " / ".join(guards) if guards else "正常"
                        tags_str = ", ".join(item["tags"]) if item["tags"] else "-"
                        cells = [
                            item["label"].replace("|", "/"),
                            (item["email"] or "-").replace("|", "/"),
                            item["browser"],
                            item["proxy_display"].replace("|", "/"),
                            tags_str.replace("|", "/"),
                            "是" if item["pinned"] else "否",
                            guard_str.replace("|", "/"),
                            str(item["open_count"]),
                            (item["notes"] or "-").replace("|", "/").replace("\n", " "),
                        ]
                        md_lines.append("| " + " | ".join(cells) + " |")

                    md_bytes = ("\n".join(md_lines) + "\n").encode("utf-8")
                    _send_attachment(
                        self,
                        md_bytes,
                        "text/markdown; charset=utf-8",
                        f"handoff-inventory-{stamp}.md",
                    )
                    return

                if path == "/api/audit-feed":
                    qs = parse_qs(parsed.query)
                    raw_limit = (qs.get("limit") or ["50"])[0]
                    try:
                        lim = int(raw_limit)
                    except ValueError:
                        lim = 50
                    acc_filter = (qs.get("account_id") or qs.get("account") or [""])[0].strip() or None
                    tool_filter = (qs.get("tool") or [""])[0].strip() or None
                    status_filter = (qs.get("status") or [""])[0].strip() or None
                    q_filter = (qs.get("q") or [""])[0].strip() or None
                    raw_since = (qs.get("since_hours") or [""])[0].strip()
                    since_hours: float | None = None
                    if raw_since:
                        try:
                            val = float(raw_since)
                            if 0 < val < 876000:
                                since_hours = val
                        except ValueError:
                            since_hours = None
                    events = store.list_audit_events(
                        limit=lim,
                        account_id=acc_filter,
                        tool=tool_filter,
                        status=status_filter,
                        q=q_filter,
                        since_hours=since_hours,
                    )
                    self._send_json({"events": events, "total": len(events)})
                    return

                if path == "/api/audit-feed/export":
                    qs = parse_qs(parsed.query)
                    fmt = (qs.get("format") or ["csv"])[0].strip().lower()
                    if fmt not in {"csv", "json"}:
                        raise ValueError("format 仅支持 csv 或 json")
                    raw_limit = (qs.get("limit") or ["500"])[0]
                    try:
                        lim = int(raw_limit)
                    except ValueError:
                        lim = 500
                    acc_filter = (qs.get("account_id") or qs.get("account") or [""])[0].strip() or None
                    tool_filter = (qs.get("tool") or [""])[0].strip() or None
                    status_filter = (qs.get("status") or [""])[0].strip() or None
                    q_filter = (qs.get("q") or [""])[0].strip() or None
                    raw_since = (qs.get("since_hours") or [""])[0].strip()
                    since_hours_exp: float | None = None
                    if raw_since:
                        try:
                            val = float(raw_since)
                            if 0 < val < 876000:
                                since_hours_exp = val
                        except ValueError:
                            since_hours_exp = None
                    events = store.list_audit_events(
                        limit=lim,
                        account_id=acc_filter,
                        tool=tool_filter,
                        status=status_filter,
                        q=q_filter,
                        since_hours=since_hours_exp,
                        max_limit=2000,
                    )
                    safe_events = [
                        {
                            **ev,
                            "detail": redact_proxy_url(str(ev.get("detail") or "")),
                            "ts_iso": datetime.fromtimestamp(float(ev.get("ts") or 0.0)).isoformat(timespec="seconds"),
                        }
                        for ev in events
                    ]
                    stamp = datetime.now().strftime("%Y%m%d")
                    if fmt == "json":
                        payload = json.dumps(
                            {
                                "exported_at": datetime.now().isoformat(timespec="seconds"),
                                "total": len(safe_events),
                                "filters": {
                                    "account_id": acc_filter or "",
                                    "tool": tool_filter or "",
                                    "status": status_filter or "",
                                    "q": q_filter or "",
                                    "since_hours": since_hours_exp,
                                },
                                "events": safe_events,
                            },
                            ensure_ascii=False,
                            indent=2,
                        ).encode("utf-8")
                        _send_attachment(
                            self,
                            payload,
                            "application/json; charset=utf-8",
                            f"handoff-audit-{stamp}.json",
                        )
                        return

                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow([
                        "id",
                        "ts_iso",
                        "account_id",
                        "account_label",
                        "tool_name",
                        "action_type",
                        "status",
                        "duration_ms",
                        "detail",
                    ])
                    for ev in safe_events:
                        writer.writerow([
                            _csv_safe_cell(ev["id"]),
                            _csv_safe_cell(ev["ts_iso"]),
                            _csv_safe_cell(ev["account_id"]),
                            _csv_safe_cell(ev["account_label"]),
                            _csv_safe_cell(ev["tool_name"]),
                            _csv_safe_cell(ev["action_type"]),
                            _csv_safe_cell(ev["status"]),
                            _csv_safe_cell(ev["duration_ms"]),
                            _csv_safe_cell(ev["detail"]),
                        ])
                    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
                    _send_attachment(
                        self,
                        csv_bytes,
                        "text/csv; charset=utf-8",
                        f"handoff-audit-{stamp}.csv",
                    )
                    return

                if path == "/api/bundles":
                    running_set = set(launcher.running_ids())
                    tag_map: dict[str, list[str]] = {}
                    for acc in store.list_accounts():
                        for t in acc.get("tags") or []:
                            clean_t = str(t).strip()
                            if not clean_t:
                                continue
                            tag_map.setdefault(clean_t, []).append(acc["id"])
                    bundles = [
                        {
                            "tag": tag_name,
                            "account_ids": ids,
                            "total": len(ids),
                            "running": sum(1 for aid in ids if aid in running_set),
                        }
                        for tag_name, ids in sorted(tag_map.items(), key=lambda kv: (-len(kv[1]), kv[0].lower()))
                    ]
                    self._send_json({"bundles": bundles})
                    return

                if path == "/api/proxy/detect":
                    self._send_json({"ok": True, **detect_local_proxy()})
                    return

                if path.startswith("/api/accounts/") and path.endswith("/secrets"):
                    acc_id = path.split("/")[3]
                    secrets = store.get_account_secrets(acc_id)
                    totp_info = generate_totp(secrets["totp_secret"]) if secrets["totp_secret"] else None
                    self._send_json({**secrets, "totp": totp_info})
                    return

                if path.startswith("/api/accounts/") and path.endswith("/playbooks"):
                    acc_id = path.split("/")[3]
                    acc = store.get_account(acc_id)
                    if not acc:
                        raise KeyError("账号不存在")
                    items = pb_store.list_for_account(acc_id, account_url=acc.get("app_url", ""))
                    self._send_json({"ok": True, "playbooks": items})
                    return

                if path.startswith("/api/official-login/poll/"):
                    profile_id = path[len("/api/official-login/poll/"):].strip("/")
                    self._send_json(launcher.detect_signed_in_account(profile_id))
                    return

                if not path.startswith("/api/"):
                    static_file, is_forbidden = _resolve_static_file(path)
                    if is_forbidden:
                        self._send_json({"error": "Forbidden"}, status=403)
                        return
                    if static_file is not None:
                        if path in ("", "/", "/index.html"):
                            self._send_index_html(static_file)
                        else:
                            self._send_file(static_file, _guess_mime_type(static_file))
                        return

                self._send_json({"error": "Not Found"}, status=404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            except KeyError as exc:
                self._send_json({"error": str(exc)}, status=404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)

        def do_POST(self) -> None:
            if not self._check_host_and_origin():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            if path.startswith("/api/"):
                if not self._check_api_auth():
                    return
                if not self._check_json_content_type():
                    return

            try:
                body = self._read_json()

                if path == "/api/accounts":
                    acc = store.create_account(body)
                    store.maybe_auto_sync_push()
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json(sanitize_account_proxy_fields(acc), status=201)
                    return

                if path == "/api/proxy/test":
                    raw_proxy = str(body.get("proxy_url") or "").strip()
                    account_id = str(body.get("account_id") or "").strip()
                    mode = "custom"
                    target_proxy = raw_proxy
                    if raw_proxy.lower() == "direct":
                        mode = "direct"
                        target_proxy = "direct"
                    elif raw_proxy == "":
                        settings = store.get_settings()
                        fl_host = (settings.get("flclash_host") or "").strip()
                        fl_port = (settings.get("flclash_port") or "").strip()
                        if fl_host and fl_port:
                            mode = "default"
                            target_proxy = f"http://{fl_host}:{fl_port}"
                        else:
                            mode = "direct"
                            target_proxy = "direct"
                    elif account_id and "***@" in raw_proxy:
                        saved = store.get_account(account_id)
                        if saved and raw_proxy == redact_proxy_url(saved.get("proxy_url") or ""):
                            target_proxy = str(saved.get("proxy_url") or "")
                    try:
                        target_proxy = validate_proxy_url(target_proxy)
                    except ValueError as exc:
                        self._send_json(
                            {
                                "ok": False,
                                "code": "INVALID_PROXY_URL",
                                "error": redact_proxy_url(str(exc)),
                            },
                            status=400,
                        )
                        return
                    res = test_proxy_connectivity(target_proxy, mode=mode)
                    self._send_json(res, status=200)
                    return

                if path == "/api/official-login/start":
                    settings = store.get_settings()
                    browser = body.get("browser") or settings.get("default_browser", "edge")
                    proxy_url = (body.get("proxy_url") or "").strip()
                    start_url = (body.get("start_url") or "").strip()
                    allow_direct = bool(body.get("allow_direct_fallback", False))
                    extra = {"allow_direct_fallback": True} if allow_direct else {}
                    res = launcher.start_official_login(
                        browser=browser,
                        proxy_url=proxy_url,
                        start_url=start_url,
                        **extra,
                    )
                    self._send_json(res)
                    return

                if path == "/api/official-login/finish":
                    profile_id = (body.get("profile_id") or "").strip()
                    if not profile_id:
                        raise ValueError("缺少 profile_id")
                    detected = launcher.detect_signed_in_account(profile_id)
                    existing = store.get_account(profile_id)
                    if existing:
                        self._send_json(sanitize_account_proxy_fields(existing), status=200)
                        return
                    email = (body.get("email") or detected.get("email") or "").strip()
                    label = (body.get("label") or detected.get("name") or (email.split("@")[0] if email else "Google 账号")).strip()
                    acc = store.create_account(
                        {
                            "id": profile_id,
                            "label": label,
                            "email": email,
                            "tier": body.get("tier") or ("hot" if len(store.list_accounts()) == 0 else "cold"),
                            "browser": body.get("browser") or store.get_settings().get("default_browser", "edge"),
                            "proxy_url": (body.get("proxy_url") or "").strip(),
                            "app_url": (body.get("app_url") or "https://mail.google.com").strip(),
                            "color": body.get("color") or "#3b82f6",
                            "notes": (body.get("notes") or "通过官方登录自动保存独立会话").strip(),
                            "pinned": bool(body.get("pinned", False)),
                            "tags": body.get("tags") or [],
                        }
                    )
                    store.touch_launched(acc["id"])
                    store.maybe_auto_sync_push()
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json(sanitize_account_proxy_fields(acc), status=201)
                    return

                if path == "/api/official-login/cancel":
                    profile_id = (body.get("profile_id") or "").strip()
                    if profile_id and not store.get_account(profile_id):
                        launcher.delete_profile_dir(profile_id)
                    self._send_json({"ok": True, "profile_id": profile_id})
                    return

                if path == "/api/flclash/assign-ports":
                    base_port = int(body.get("base_port", 17890) or 17890)
                    accounts = store.list_accounts()
                    assignments = build_multiport_assignments(accounts, base_port=base_port)
                    for item in assignments:
                        store.update_account(item["id"], {"proxy_url": item["proxy_url"]})
                    updated_accounts = store.list_accounts()
                    store.maybe_auto_sync_push()
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json(
                        {
                            "ok": True,
                            "base_port": base_port,
                            "assignments": assignments,
                            "multiport_js": generate_flclash_multiport_js(updated_accounts, base_port=base_port),
                            "multiport_yaml": generate_flclash_multiport_yaml(updated_accounts, base_port=base_port),
                            "message": f"已为 {len(assignments)} 个账号分配独立端口 ({base_port + 1}~{base_port + len(assignments)})"
                            if assignments
                            else "当前暂无账号可分配端口",
                        }
                    )
                    return

                if path == "/api/sync/config":
                    st = store.configure_sync(
                        sync_folder=str(body.get("sync_folder") or ""),
                        sync_auto=body.get("sync_auto", False),
                        passphrase=body.get("passphrase"),
                    )
                    self._send_json({"ok": True, **st, "message": "云盘同步配置已保存"})
                    return

                if path == "/api/sync/push":
                    res = store.sync_push(
                        folder=str(body.get("sync_folder") or ""),
                        passphrase=str(body.get("passphrase") or ""),
                    )
                    self._send_json(res)
                    return

                if path == "/api/sync/pull":
                    res = store.sync_pull(
                        folder=str(body.get("sync_folder") or ""),
                        passphrase=str(body.get("passphrase") or ""),
                    )
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json(res)
                    return

                if path == "/api/settings":
                    settings = store.update_public_settings(body)
                    public_settings = {k: v for k, v in settings.items() if k != "sync_passphrase_enc"}
                    self._send_json(public_settings)
                    return

                if path == "/api/data-dir":
                    if os.environ.get("HANDOFF_DATA_DIR", "").strip():
                        raise ValueError("当前已通过环境变量 HANDOFF_DATA_DIR 锁定数据目录，请先取消该环境变量")
                    raw_dir = str(body.get("data_dir") or "").strip()
                    migrate = bool(body.get("migrate", False))
                    old_dir = store.db_path.parent.resolve()
                    target_dir = (
                        Path(os.path.expandvars(raw_dir)).expanduser().resolve()
                        if raw_dir
                        else default_data_dir_for_base(BASE_DIR).resolve()
                    )
                    has_existing_vault = (target_dir / "vault.db").is_file()
                    migrated = False
                    if migrate and not has_existing_vault and old_dir != target_dir:
                        migrated = _migrate_data_dir_contents(old_dir, target_dir)
                    final_dir = set_configured_data_dir(raw_dir)
                    store.switch_db_path(final_dir / "vault.db")
                    pb_store.switch_root_dir(final_dir / "playbooks")
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json(
                        {
                            "ok": True,
                            "data_dir": str(final_dir),
                            "default_data_dir": str(default_data_dir_for_base(BASE_DIR).resolve()),
                            "data_dir_custom": bool(raw_dir),
                            "has_existing_vault": has_existing_vault,
                            "migrated": migrated,
                            "accounts_count": len(store.list_accounts()),
                        }
                    )
                    return

                if path == "/api/data-dir/import-legacy":
                    raw_src = str(body.get("source_dir") or "").strip()
                    if not raw_src:
                        raise ValueError("缺少 source_dir 参数")
                    src_dir = Path(os.path.expandvars(raw_src)).expanduser().resolve()
                    cur_dir = store.db_path.parent.resolve()
                    if src_dir == cur_dir:
                        raise ValueError("源目录与当前数据目录相同")
                    if not (src_dir / "vault.db").is_file():
                        raise ValueError(f"未在目标目录找到 vault.db：{src_dir}")
                    if len(store.list_accounts()) > 0:
                        raise ValueError("当前数据目录已有账号，为防止覆盖请先导出备份或切换目录")
                    # Close / remove empty vault.db before copying legacy vault.db into cur_dir
                    cur_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_dir / "vault.db", cur_dir / "vault.db")
                    for sub_name in ("profiles", "playbooks"):
                        s_sub = src_dir / sub_name
                        d_sub = cur_dir / sub_name
                        if s_sub.is_dir():
                            shutil.copytree(s_sub, d_sub, dirs_exist_ok=True)
                    store.switch_db_path(cur_dir / "vault.db")
                    pb_store.switch_root_dir(cur_dir / "playbooks")
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json(
                        {
                            "ok": True,
                            "source_dir": str(src_dir),
                            "data_dir": str(cur_dir),
                            "accounts_count": len(store.list_accounts()),
                            "message": f"已迁移旧版数据（共 {len(store.list_accounts())} 个账号）",
                        }
                    )
                    return

                if path == "/api/data-dir/open":
                    cur_dir = store.db_path.parent.resolve()
                    cur_dir.mkdir(parents=True, exist_ok=True)
                    if sys.platform == "win32":
                        os.startfile(str(cur_dir))  # type: ignore[attr-defined]
                    elif sys.platform == "darwin":
                        subprocess.Popen(["open", str(cur_dir)])
                    else:
                        subprocess.Popen(["xdg-open", str(cur_dir)])
                    self._send_json({"ok": True, "data_dir": str(cur_dir)})
                    return

                if path == "/api/dialog/folder":
                    initial = str(body.get("initial_dir") or store.db_path.parent.resolve())
                    selected = ""
                    if callable(on_pick_folder):
                        selected = str(on_pick_folder(initial) or "").strip()
                    else:
                        selected = _pick_folder_fallback(initial)
                    self._send_json({"ok": True, "path": selected})
                    return

                if path == "/api/update/apply":
                    settings = store.get_settings()
                    host = (settings.get("flclash_host") or "").strip()
                    port = (settings.get("flclash_port") or "").strip()
                    proxy_url = f"http://{host}:{port}" if host and port else ""
                    st = updater.start_apply(
                        asset_url=str(body.get("asset_url") or ""),
                        asset_name=str(body.get("asset_name") or ""),
                        install_kind=str(body.get("install_kind") or ""),
                        proxy_url=proxy_url,
                    )
                    self._send_json({"ok": True, **st})
                    return

                if path == "/api/clipboard":
                    text = str(body.get("text") or "")
                    if not text:
                        raise ValueError("缺少要复制的文本")
                    copy_secret_to_clipboard(text, clear_after_seconds=0)
                    self._send_json({"ok": True})
                    return

                if path == "/api/window/show":
                    shown = False
                    if on_show_window:
                        on_show_window()
                        shown = True
                    self._send_json({"ok": True, "shown": shown})
                    return

                if path == "/api/mcp/warmup":
                    res = warmup_playwright_mcp()
                    self._send_json(res, status=200 if res.get("ok") else 400)
                    return

                if path == "/api/mcp/install":
                    from hub.mcp_server import install_mcp_config_for_client

                    client = str(body.get("client") or "").strip()
                    include_skill = bool(body.get("include_skill", True))
                    res = install_mcp_config_for_client(client, include_skill=include_skill)
                    self._send_json(res)
                    return

                if path == "/api/skill/install":
                    from hub.mcp_server import install_skill_locally

                    res = install_skill_locally()
                    self._send_json(res)
                    return

                if path == "/api/router/register":
                    res = register_as_browser(open_settings=bool(body.get("open_settings", False)))
                    self._send_json(res)
                    return

                if path == "/api/router/unregister":
                    res = unregister_as_browser()
                    self._send_json(res)
                    return

                if path == "/api/router/open-settings":
                    open_windows_default_apps()
                    self._send_json({"ok": True, "message": "已打开 Windows 默认应用设置"})
                    return

                if path == "/api/router/test":
                    res = launch_test_picker(str(body.get("url") or ""))
                    self._send_json(res)
                    return

                if path == "/api/autostart":
                    enabled = set_autostart(bool(body.get("enabled")))
                    self._send_json({"autostart": enabled})
                    return

                if path == "/api/vault/export":
                    bundle = store.export_portable(body.get("passphrase", ""))
                    if body.get("save_to_disk"):
                        from datetime import date

                        downloads_dir = Path.home() / "Downloads"
                        if not downloads_dir.exists():
                            downloads_dir = Path.home()
                        downloads_dir.mkdir(parents=True, exist_ok=True)
                        stem = f"handoff_backup_{date.today().isoformat()}"
                        target = downloads_dir / f"{stem}.ghub"
                        idx = 1
                        while target.exists():
                            target = downloads_dir / f"{stem}_{idx}.ghub"
                            idx += 1
                        tmp_path = target.with_suffix(".ghub.tmp")
                        tmp_path.write_text(
                            json.dumps(bundle, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                        os.replace(tmp_path, target)
                        if body.get("reveal", True):
                            try:
                                if sys.platform == "win32":
                                    subprocess.Popen(["explorer.exe", f"/select,{target}"])
                                elif sys.platform == "darwin":
                                    subprocess.Popen(["open", "-R", str(target)])
                                else:
                                    subprocess.Popen(["xdg-open", str(target.parent)])
                            except Exception:
                                pass
                        self._send_json(
                            {
                                "ok": True,
                                "saved_path": str(target),
                                "bundle": bundle,
                            }
                        )
                        return
                    self._send_json(bundle)
                    return

                if path == "/api/playbooks":
                    from hub.playbooks import scan_playbook_risks

                    acc_id_val = str(body.get("account_id") or "").strip() or None
                    scope_val = str(body.get("scope") or ("account" if acc_id_val else "all")).strip()
                    saved = pb_store.save(
                        name=str(body.get("name") or ""),
                        description=str(body.get("description") or ""),
                        content=str(body.get("content") or ""),
                        account_id=acc_id_val,
                        site=body.get("site") or None,
                        url=body.get("url") or None,
                        scope=scope_val,
                        source="user",
                        slug=body.get("slug") or None,
                    )
                    risks = scan_playbook_risks(
                        str(saved.get("content") or ""), str(saved.get("site") or "general")
                    )
                    saved_out = dict(saved)
                    saved_out["risk_warnings"] = risks
                    self._send_json({"ok": True, "playbook": saved_out, "risk_warnings": risks}, status=201)
                    return

                if path == "/api/bundles/launch":
                    tag = str(body.get("tag") or "").strip()
                    if not tag:
                        raise ValueError("请指定要启动的标签名称 tag")
                    enable_cdp = bool(body.get("enable_cdp", True))
                    mode = str(body.get("mode") or "normal").strip()
                    if mode not in ("normal", "incognito"):
                        mode = "normal"
                    matching = [a for a in store.list_accounts() if tag in (a.get("tags") or [])]
                    launched: list[dict[str, Any]] = []
                    reused: list[dict[str, Any]] = []
                    failed: list[dict[str, Any]] = []
                    for acc in matching:
                        try:
                            res = launcher.launch(acc["id"], mode=mode, enable_cdp=enable_cdp)
                            item = {
                                "id": acc["id"],
                                "label": acc["label"],
                                "cdp_port": res.get("cdp_port"),
                                "cdp_http": res.get("cdp_http"),
                                "reused": bool(res.get("reused")),
                            }
                            if res.get("reused"):
                                reused.append(item)
                            else:
                                launched.append(item)
                        except Exception as exc:
                            failed.append(
                                {
                                    "id": acc["id"],
                                    "label": acc["label"],
                                    "error": redact_proxy_url(str(exc)),
                                }
                            )
                    self._send_json(
                        {
                            "ok": True,
                            "tag": tag,
                            "launched": launched,
                            "reused": reused,
                            "failed": failed,
                        }
                    )
                    return

                if path == "/api/bundles/stop":
                    tag = str(body.get("tag") or "").strip()
                    if not tag:
                        raise ValueError("请指定要关闭的标签名称 tag")
                    running_set = set(launcher.running_ids())
                    matching = [a for a in store.list_accounts() if tag in (a.get("tags") or [])]
                    stopped: list[dict[str, Any]] = []
                    already_stopped: list[dict[str, Any]] = []
                    for acc in matching:
                        if acc["id"] not in running_set:
                            already_stopped.append({"id": acc["id"], "label": acc["label"]})
                            continue
                        try:
                            launcher.stop(acc["id"])
                            stopped.append({"id": acc["id"], "label": acc["label"]})
                        except Exception:
                            already_stopped.append({"id": acc["id"], "label": acc["label"]})
                    self._send_json(
                        {
                            "ok": True,
                            "tag": tag,
                            "stopped": stopped,
                            "already_stopped": already_stopped,
                        }
                    )
                    return

                if path == "/api/vault/import":
                    res = store.import_portable(body.get("bundle", {}), body.get("passphrase", ""))
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json(res)
                    return

                if path == "/api/ai-guard/pause-all":
                    affected = store.set_all_ai_paused(True)
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json({"ok": True, "affected": affected, "paused": True})
                    return

                if path == "/api/ai-guard/resume-all":
                    affected = store.set_all_ai_paused(False)
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json({"ok": True, "affected": affected, "paused": False})
                    return

                if path == "/api/tags/rename":
                    old_tag = str(body.get("old_tag") or "").strip()
                    new_tag = str(body.get("new_tag") or "").strip()
                    affected = store.rename_tag(old_tag, new_tag)
                    if affected > 0 and on_accounts_changed:
                        on_accounts_changed()
                    self._send_json({"ok": True, "old_tag": old_tag, "new_tag": new_tag, "affected": affected})
                    return

                if path == "/api/tags/delete":
                    tag = str(body.get("tag") or "").strip()
                    affected = store.delete_tag(tag)
                    if affected > 0 and on_accounts_changed:
                        on_accounts_changed()
                    self._send_json({"ok": True, "tag": tag, "affected": affected})
                    return

                if path == "/api/workspace-sets":
                    ws = store.save_workspace_set(body)
                    self._send_json({"ok": True, "set": ws})
                    return

                if path == "/api/accounts/import-inventory":
                    res = store.import_inventory_template(body)
                    if res["created"] > 0 and on_accounts_changed:
                        on_accounts_changed()
                    self._send_json({"ok": True, **res})
                    return

                if path == "/api/proxy-profiles":
                    prof = store.save_proxy_profile(body)
                    self._send_json({"ok": True, "profile": prof})
                    return

                if path == "/api/accounts/launch-recent":
                    raw_days = body.get("days", 2)
                    try:
                        days_val = max(1, min(30, int(raw_days)))
                    except (TypeError, ValueError):
                        days_val = 2
                    raw_limit = body.get("limit", 8)
                    try:
                        lim = max(1, min(8, int(raw_limit)))
                    except (TypeError, ValueError):
                        lim = 8
                    enable_cdp = bool(body.get("enable_cdp", False))
                    recent_info = store.get_recent_accounts(days=days_val)
                    candidates = recent_info.get("yesterday") or recent_info.get("recent") or []
                    running_set = set(launcher.running_ids())
                    launched: list[dict[str, Any]] = []
                    already_running: list[dict[str, Any]] = []
                    failed: list[dict[str, Any]] = []
                    for item in candidates[:lim]:
                        aid = item["id"]
                        if aid in running_set:
                            already_running.append({"id": aid, "label": item["label"]})
                            continue
                        try:
                            res = launcher.launch(aid, mode="normal", enable_cdp=enable_cdp)
                            launched.append({"id": aid, "label": item["label"], "reused": bool(res.get("reused"))})
                        except Exception as exc:
                            failed.append({"id": aid, "label": item["label"], "error": redact_proxy_url(str(exc))})
                    self._send_json(
                        {
                            "ok": True,
                            "launched": launched,
                            "already_running": already_running,
                            "failed": failed,
                        }
                    )
                    return

                if path == "/api/accounts/batch":
                    raw_ids = body.get("account_ids")
                    if not isinstance(raw_ids, list):
                        raise ValueError("account_ids 必须为数组")
                    act = str(body.get("action") or "").strip()
                    raw_tags = body.get("tags")
                    tags_arg = raw_tags if isinstance(raw_tags, list) else None
                    res = store.batch_update_accounts(raw_ids, act, tags=tags_arg)
                    if res["updated_count"] > 0 and on_accounts_changed:
                        on_accounts_changed()
                    safe_accs = [sanitize_account_proxy_fields(a) for a in res["accounts"]]
                    self._send_json(
                        {
                            "ok": True,
                            "updated_count": res["updated_count"],
                            "accounts": safe_accs,
                        }
                    )
                    return

                if path == "/api/accounts/clear-cache/batch":
                    running_set = set(launcher.running_ids())
                    cleaned = 0
                    skipped_running = 0
                    total_freed = 0
                    for acc in store.list_accounts():
                        aid = acc["id"]
                        if aid in running_set or launcher.is_running(aid):
                            skipped_running += 1
                            continue
                        try:
                            res = launcher.clear_profile_cache(aid)
                            total_freed += int(res.get("freed_bytes") or 0)
                            cleaned += 1
                        except Exception:
                            skipped_running += 1
                    self._send_json(
                        {
                            "ok": True,
                            "cleaned": cleaned,
                            "skipped_running": skipped_running,
                            "freed_bytes": total_freed,
                            "freed_mb": round(total_freed / (1024 * 1024), 2),
                        }
                    )
                    return

                if path == "/api/accounts/health/batch":
                    scope = str(body.get("scope") or "running").strip().lower()
                    if scope not in {"running", "selected"}:
                        raise ValueError("scope 仅支持 running 或 selected")
                    acc_map = {a["id"]: a for a in store.list_accounts()}
                    if scope == "running":
                        target_ids = [
                            aid
                            for aid in launcher.running_ids()
                            if aid in acc_map and launcher.get_cdp_info(aid)
                        ]
                    else:
                        raw_ids = body.get("account_ids")
                        if not isinstance(raw_ids, list):
                            raise ValueError("selected 模式下 account_ids 必须为数组")
                        target_ids = [
                            str(aid).strip()
                            for aid in raw_ids
                            if str(aid).strip() in acc_map
                        ]
                    raw_results = launcher.batch_check_login_health(target_ids, max_workers=3, timeout=5.0)
                    enriched_results = [
                        {
                            **item,
                            "label": acc_map[item["account_id"]]["label"],
                        }
                        for item in raw_results
                        if item["account_id"] in acc_map
                    ]
                    healthy_cnt = sum(1 for r in enriched_results if r.get("status") == "healthy")
                    needs_login_cnt = sum(1 for r in enriched_results if r.get("status") == "needs_login")
                    self._send_json(
                        {
                            "ok": True,
                            "scope": scope,
                            "checked": len(enriched_results),
                            "healthy": healthy_cnt,
                            "needs_login": needs_login_cnt,
                            "results": enriched_results,
                        }
                    )
                    return

                parts = path.strip("/").split("/")
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "workspace-sets" and parts[3] in {"launch", "stop"}:
                    ws_id, ws_act = parts[2], parts[3]
                    ws = store.get_workspace_set(ws_id)
                    if not ws:
                        self._send_json({"error": "情景组不存在"}, status=404)
                        return
                    acc_map = {a["id"]: a for a in store.list_accounts()}
                    running_set = set(launcher.running_ids())
                    if ws_act == "launch":
                        enable_cdp = bool(body.get("enable_cdp", False))
                        launched: list[dict[str, Any]] = []
                        already_running: list[dict[str, Any]] = []
                        failed: list[dict[str, Any]] = []
                        for aid in ws["account_ids"][:8]:
                            if aid not in acc_map:
                                continue
                            label = acc_map[aid]["label"]
                            if aid in running_set:
                                already_running.append({"id": aid, "label": label})
                                continue
                            try:
                                res = launcher.launch(aid, mode="normal", enable_cdp=enable_cdp)
                                launched.append({"id": aid, "label": label, "reused": bool(res.get("reused"))})
                            except Exception as exc:
                                failed.append({"id": aid, "label": label, "error": redact_proxy_url(str(exc))})
                        self._send_json(
                            {
                                "ok": True,
                                "id": ws_id,
                                "name": ws["name"],
                                "launched": launched,
                                "already_running": already_running,
                                "failed": failed,
                            }
                        )
                        return

                    stopped: list[dict[str, Any]] = []
                    already_stopped: list[dict[str, Any]] = []
                    for aid in ws["account_ids"]:
                        if aid not in acc_map:
                            continue
                        label = acc_map[aid]["label"]
                        if aid not in running_set:
                            already_stopped.append({"id": aid, "label": label})
                            continue
                        try:
                            launcher.stop(aid)
                            stopped.append({"id": aid, "label": label})
                        except Exception:
                            already_stopped.append({"id": aid, "label": label})
                    self._send_json(
                        {
                            "ok": True,
                            "id": ws_id,
                            "name": ws["name"],
                            "stopped": stopped,
                            "already_stopped": already_stopped,
                        }
                    )
                    return

                if len(parts) == 4 and parts[0] == "api" and parts[1] == "proxy-profiles" and parts[3] == "test":
                    pid = parts[2]
                    prof = store.get_proxy_profile(pid, include_raw_url=True)
                    if not prof:
                        self._send_json({"error": "代理预设不存在"}, status=404)
                        return
                    probe = _probe_proxy_tcp(str(prof.get("proxy_url") or ""), timeout=3.0)
                    self._send_json({"ok": True, "id": pid, "name": prof["name"], **probe})
                    return

                if len(parts) == 4 and parts[0] == "api" and parts[1] == "accounts":
                    acc_id, action = parts[2], parts[3]

                    if action == "launch":
                        mode = body.get("mode", "normal")
                        target_url = body.get("url")
                        enable_cdp = bool(body.get("enable_cdp", False))
                        allow_direct = bool(body.get("allow_direct_fallback", False))
                        extra: dict[str, Any] = {}
                        if allow_direct:
                            extra["allow_direct_fallback"] = True
                        if body.get("show"):
                            extra["minimize"] = False
                        elif "minimize" in body and body.get("minimize") is not None:
                            extra["minimize"] = bool(body.get("minimize"))
                        res = launcher.launch(
                            acc_id,
                            mode=mode,
                            target_url=target_url,
                            enable_cdp=enable_cdp,
                            **extra,
                        )
                        self._send_json(res)
                        return

                    if action == "cdp":
                        acc = store.get_account(acc_id)
                        if not acc:
                            raise KeyError("账号不存在")
                        allow_direct = bool(body.get("allow_direct_fallback", False))
                        extra = {"allow_direct_fallback": True} if allow_direct else {}
                        res = launcher.launch(
                            acc_id,
                            mode="normal",
                            enable_cdp=True,
                            **extra,
                        )
                        snippets = build_agent_snippets(
                            res["cdp_http"],
                            res.get("cdp_ws", ""),
                            label=acc["label"],
                            app_url=acc.get("app_url", ""),
                            email=acc.get("email", ""),
                        )
                        self._send_json(
                            {
                                "ok": True,
                                "account_id": acc_id,
                                "label": acc["label"],
                                "cdp_port": res["cdp_port"],
                                "cdp_http": res["cdp_http"],
                                "cdp_ws": res.get("cdp_ws", ""),
                                "reused": bool(res.get("reused")),
                                "snippets": snippets,
                                "message": res.get("message") or f"CDP / MCP 桥接已就绪 (127.0.0.1:{res['cdp_port']})",
                            }
                        )
                        return

                    if action == "pin":
                        pinned_val = bool(body["pinned"]) if "pinned" in body and body["pinned"] is not None else None
                        acc = store.toggle_pin(acc_id, pinned=pinned_val)
                        store.maybe_auto_sync_push()
                        if on_accounts_changed:
                            on_accounts_changed()
                        self._send_json(sanitize_account_proxy_fields(acc))
                        return

                    if action == "ai-guard":
                        ai_ro = bool(body["ai_readonly"]) if "ai_readonly" in body and body["ai_readonly"] is not None else None
                        ai_pa = bool(body["ai_paused"]) if "ai_paused" in body and body["ai_paused"] is not None else None
                        ai_dom = body["ai_allowed_domains"] if "ai_allowed_domains" in body and body["ai_allowed_domains"] is not None else None
                        acc = store.set_ai_guard(
                            acc_id,
                            ai_readonly=ai_ro,
                            ai_paused=ai_pa,
                            ai_allowed_domains=ai_dom,
                        )
                        if on_accounts_changed:
                            on_accounts_changed()
                        self._send_json({"ok": True, "account": sanitize_account_proxy_fields(acc)})
                        return

                    if action == "health-check":
                        acc = store.get_account(acc_id)
                        if not acc:
                            raise KeyError("账号不存在")
                        res = launcher.check_login_health(acc_id)
                        self._send_json({"ok": True, "account_id": acc_id, **res})
                        return

                    if action == "clear-cache":
                        acc = store.get_account(acc_id)
                        if not acc:
                            raise KeyError("账号不存在")
                        if launcher.is_running(acc_id):
                            self._send_json({"error": "请先关闭该独立窗口再清理缓存"}, status=409)
                            return
                        res = launcher.clear_profile_cache(acc_id)
                        self._send_json(res)
                        return

                    if action == "duplicate":
                        if not store.get_account(acc_id):
                            self._send_json({"error": "账号不存在"}, status=404)
                            return
                        duplicated = store.duplicate_account(acc_id)
                        store.maybe_auto_sync_push()
                        if on_accounts_changed:
                            on_accounts_changed()
                        self._send_json({"ok": True, "account": sanitize_account_proxy_fields(duplicated)})
                        return

                    if action == "test-proxy":
                        acc = store.get_account(acc_id)
                        if not acc:
                            raise KeyError("账号不存在")
                        raw_proxy = ""
                        prof_id = str(acc.get("proxy_profile_id") or "").strip()
                        if prof_id:
                            prof = store.get_proxy_profile(prof_id, include_raw_url=True)
                            if prof:
                                raw_proxy = str(prof.get("proxy_url") or "").strip()
                        if not raw_proxy:
                            raw_proxy = str(acc.get("proxy_url") or "").strip()
                        if not raw_proxy or raw_proxy.lower() == "direct":
                            self._send_json(
                                {
                                    "ok": True,
                                    "account_id": acc_id,
                                    "mode": "direct",
                                    "reachable": True,
                                    "latency_ms": 0.0,
                                    "proxy_display": "直连",
                                    "error": "",
                                    "message": "当前为直连模式",
                                }
                            )
                            return

                        probe = _probe_proxy_tcp(raw_proxy, timeout=3.0)
                        self._send_json({"ok": True, "account_id": acc_id, **probe})
                        return

                    if action == "stop":
                        if not store.get_account(acc_id):
                            raise KeyError("账号不存在")
                        res = launcher.stop(acc_id)
                        self._send_json(res)
                        return

                    if action == "reauth":
                        # 1. Launch isolated profile directly to Google ServiceLogin?Email=...
                        allow_direct = bool(body.get("allow_direct_fallback", False))
                        extra = {"allow_direct_fallback": True} if allow_direct else {}
                        res = launcher.launch(acc_id, mode="reauth", **extra)
                        # 2. Optionally pre-copy password to clipboard (auto-clears in 30s)
                        secrets = store.get_account_secrets(acc_id)
                        settings = store.get_settings()
                        clear_sec = int(settings.get("clipboard_clear_sec", "30") or "30")
                        copied = ""
                        if secrets["password"]:
                            copy_secret_to_clipboard(secrets["password"], clear_after_seconds=clear_sec)
                            copied = "password"
                        totp_info = generate_totp(secrets["totp_secret"]) if secrets["totp_secret"] else None
                        self._send_json(
                            {
                                **res,
                                "copied": copied,
                                "clear_after_sec": clear_sec,
                                "has_totp": bool(secrets["totp_secret"]),
                                "totp": totp_info,
                            }
                        )
                        return

                    if action == "copy":
                        field = body.get("field", "password")
                        secrets = store.get_account_secrets(acc_id)
                        settings = store.get_settings()
                        clear_sec = int(settings.get("clipboard_clear_sec", "30") or "30")
                        if field == "totp":
                            if not secrets["totp_secret"]:
                                raise ValueError("该账号未配置 2FA 密钥")
                            val = str(generate_totp(secrets["totp_secret"])["code"])
                        elif field in ("email", "password", "backup_codes", "extra_keys"):
                            val = secrets[field]
                            if not val:
                                raise ValueError("该字段为空")
                        else:
                            raise ValueError("不支持的复制字段")
                        copy_secret_to_clipboard(val, clear_after_seconds=clear_sec)
                        self._send_json({"ok": True, "field": field, "clear_after_sec": clear_sec})
                        return

                    if action == "shortcut":
                        lnk = launcher.create_desktop_shortcut(acc_id, app_mode=bool(body.get("app_mode")))
                        self._send_json({"ok": True, "path": lnk})
                        return

                    if action == "playbooks":
                        acc = store.get_account(acc_id)
                        if not acc:
                            raise KeyError("账号不存在")
                        saved = pb_store.save(
                            name=str(body.get("name") or ""),
                            description=str(body.get("description") or ""),
                            content=str(body.get("content") or ""),
                            account_id=acc_id,
                            site=body.get("site") or None,
                            url=body.get("url") or acc.get("app_url") or None,
                            scope=str(body.get("scope") or "account"),
                            source="user",
                            slug=body.get("slug") or None,
                        )
                        self._send_json({"ok": True, "playbook": saved}, status=201)
                        return

                if len(parts) == 5 and parts[0] == "api" and parts[1] == "playbooks" and parts[4] == "verify":
                    site = unquote(parts[2])
                    slug = unquote(parts[3])
                    target_bucket = site
                    if pb_store.get(site, slug) is None:
                        for cand in pb_store.list_all():
                            if cand.get("slug") == slug and (
                                cand.get("bucket") == site or cand.get("site") == site
                            ):
                                target_bucket = str(cand.get("bucket") or site)
                                break
                    updated = pb_store.verify(target_bucket, slug)
                    self._send_json({"ok": True, "playbook": updated})
                    return

                self._send_json({"error": "Not Found"}, status=404)
            except PayloadTooLargeError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            except ProxyUnreachableError as exc:
                self._send_json(
                    {
                        "error": redact_proxy_url(str(exc)),
                        "code": "PROXY_UNREACHABLE",
                        "proxy": redact_proxy_url(exc.proxy_url),
                        "host_port": redact_proxy_url(exc.host_port),
                    },
                    status=409,
                )
            except (ValueError, KeyError) as exc:
                self._send_json({"error": redact_proxy_url(str(exc))}, status=400)
            except Exception as exc:
                self._send_json({"error": redact_proxy_url(str(exc))}, status=500)

        def do_PUT(self) -> None:
            if not self._check_host_and_origin():
                return
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/"):
                if not self._check_api_auth():
                    return
                if not self._check_json_content_type():
                    return
            parts = parsed.path.strip("/").split("/")
            try:
                if parsed.path == "/api/audit-feed":
                    deleted = store.clear_audit_events()
                    self._send_json({"ok": True, "deleted": deleted})
                    return
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "accounts" and parts[3] == "ai-lease":
                    acc_id = parts[2]
                    acc = store.get_account(acc_id)
                    released = store.release_ai_lease(acc_id, holder_id=None)
                    if released:
                        store.append_audit_event(
                            acc_id,
                            acc["label"] if acc else acc_id,
                            "release_ai_lease",
                            "system",
                            "ok",
                            detail="用户在控制台强制释放了独立窗口 AI 租约",
                            duration_ms=0.0,
                        )
                    self._send_json({"ok": True, "released": released})
                    return
                if len(parts) == 3 and parts[0] == "api" and parts[1] == "accounts":
                    acc = store.update_account(parts[2], self._read_json())
                    store.maybe_auto_sync_push()
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json(sanitize_account_proxy_fields(acc))
                    return
                self._send_json({"error": "Not Found"}, status=404)
            except PayloadTooLargeError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            except ProxyUnreachableError as exc:
                self._send_json(
                    {
                        "error": redact_proxy_url(str(exc)),
                        "code": "PROXY_UNREACHABLE",
                        "proxy": redact_proxy_url(exc.proxy_url),
                        "host_port": redact_proxy_url(exc.host_port),
                    },
                    status=409,
                )
            except (ValueError, KeyError) as exc:
                self._send_json({"error": redact_proxy_url(str(exc))}, status=400)
            except Exception as exc:
                self._send_json({"error": redact_proxy_url(str(exc))}, status=500)

        def do_PATCH(self) -> None:
            if not self._check_host_and_origin():
                return
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/"):
                if not self._check_api_auth():
                    return
                if not self._check_json_content_type():
                    return
            self._send_json({"error": "Not Found"}, status=404)

        def do_DELETE(self) -> None:
            if not self._check_host_and_origin():
                return
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/"):
                if not self._check_api_auth():
                    return
                if not self._check_json_content_type():
                    return
            parts = parsed.path.strip("/").split("/")
            try:
                if parsed.path == "/api/audit-feed":
                    deleted = store.clear_audit_events()
                    self._send_json({"ok": True, "deleted": deleted})
                    return
                if len(parts) == 3 and parts[0] == "api" and parts[1] == "proxy-profiles":
                    deleted = store.delete_proxy_profile(parts[2])
                    if not deleted:
                        self._send_json({"error": "代理预设不存在"}, status=404)
                        return
                    self._send_json({"ok": True, "deleted": True, "id": parts[2]})
                    return
                if len(parts) == 3 and parts[0] == "api" and parts[1] == "workspace-sets":
                    deleted = store.delete_workspace_set(parts[2])
                    if not deleted:
                        self._send_json({"error": "情景组不存在"}, status=404)
                        return
                    self._send_json({"ok": True, "deleted": True, "id": parts[2]})
                    return
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "accounts" and parts[3] == "ai-lease":
                    acc_id = parts[2]
                    acc = store.get_account(acc_id)
                    released = store.release_ai_lease(acc_id, holder_id=None)
                    if released:
                        store.append_audit_event(
                            acc_id,
                            acc["label"] if acc else acc_id,
                            "release_ai_lease",
                            "system",
                            "ok",
                            detail="用户在控制台强制释放了独立窗口 AI 租约",
                            duration_ms=0.0,
                        )
                    self._send_json({"ok": True, "released": released})
                    return
                if len(parts) == 3 and parts[0] == "api" and parts[1] == "accounts":
                    acc_id = parts[2]
                    store.delete_account(acc_id)
                    if "wipe=1" in parsed.query:
                        launcher.delete_profile_dir(acc_id)
                    store.maybe_auto_sync_push()
                    if on_accounts_changed:
                        on_accounts_changed()
                    self._send_json({"ok": True})
                    return
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "playbooks":
                    site = unquote(parts[2])
                    slug = unquote(parts[3])
                    deleted = pb_store.delete(site, slug)
                    if not deleted:
                        for cand in pb_store.list_all():
                            if cand.get("slug") == slug and (
                                cand.get("bucket") == site or cand.get("site") == site
                            ):
                                deleted = pb_store.delete(str(cand.get("bucket") or site), slug)
                                break
                    if not deleted:
                        self._send_json({"error": "Playbook not found"}, status=404)
                        return
                    self._send_json({"ok": True, "deleted": True})
                    return

                self._send_json({"error": "Not Found"}, status=404)
            except PayloadTooLargeError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            except ProxyUnreachableError as exc:
                self._send_json(
                    {
                        "error": redact_proxy_url(str(exc)),
                        "code": "PROXY_UNREACHABLE",
                        "proxy": redact_proxy_url(exc.proxy_url),
                        "host_port": redact_proxy_url(exc.host_port),
                    },
                    status=409,
                )
            except (ValueError, KeyError) as exc:
                self._send_json({"error": redact_proxy_url(str(exc))}, status=400)
            except Exception as exc:
                self._send_json({"error": redact_proxy_url(str(exc))}, status=500)

    return Handler


def create_server(
    store: VaultStore,
    launcher: BrowserLauncher,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    on_accounts_changed: Any = None,
    on_show_window: Any = None,
    on_pick_folder: Any = None,
    on_quit: Any = None,
    api_token: str | None = None,
) -> ThreadingHTTPServer:
    token = api_token if api_token is not None else secrets.token_urlsafe(32)
    handler_cls = make_handler(
        store,
        launcher,
        on_accounts_changed=on_accounts_changed,
        on_show_window=on_show_window,
        on_pick_folder=on_pick_folder,
        on_quit=on_quit,
        api_token=token,
    )
    srv = ThreadingHTTPServer((host, port), handler_cls)
    srv.api_token = token  # type: ignore[attr-defined]
    return srv
