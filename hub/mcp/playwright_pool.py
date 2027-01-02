"""多账号 @playwright/mcp 子进程池与无状态 stdio JSON-RPC 转发器。

负责按需为每个隔离账号懒启动一个 ``@playwright/mcp --cdp-endpoint ...`` 子进程，
给所有 proxied ``browser_*`` 工具注入必填参数 ``account``，并在转发时剥离 ``account``。
所有护栏、租约与审计校验均在 ``hub/mcp/server.py`` 统一前置执行。
"""

from __future__ import annotations

import asyncio
import atexit
import copy
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import psutil

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PROTOCOL_VERSION = "2024-11-05"
_IDLE_TTL_SECONDS = 600.0
_ACTIVE_PIDS: set[int] = set()

# 常见内置 @playwright/mcp 工具清单兜底，避免首次 npx 冷启动卡死 tools/list。
BUILTIN_TOOL_NAMES: tuple[tuple[str, str], ...] = (
    ("browser_navigate", "Navigate to a URL inside the specified Handoff isolated account window."),
    ("browser_navigate_back", "Go back to the previous page."),
    ("browser_snapshot", "Capture an accessibility snapshot of the current page."),
    ("browser_click", "Click an element on the page by ref."),
    ("browser_type", "Type text into an editable element."),
    ("browser_fill_form", "Fill multiple form fields at once."),
    ("browser_select_option", "Select an option in a dropdown."),
    ("browser_hover", "Hover over an element on the page."),
    ("browser_press_key", "Press a keyboard key."),
    ("browser_drag", "Drag and drop between two elements."),
    ("browser_wait_for", "Wait for text or time on the page."),
    ("browser_tabs", "List, create, close, or select tabs."),
    ("browser_take_screenshot", "Take a screenshot of the current page."),
    ("browser_console_messages", "List browser console messages."),
    ("browser_network_requests", "List recent network requests."),
    ("browser_evaluate", "Evaluate JavaScript expression on the page."),
    ("browser_file_upload", "Upload one or multiple files into the active file chooser."),
    ("browser_handle_dialog", "Accept or dismiss a browser dialog."),
    ("browser_resize", "Resize the browser viewport."),
    ("browser_close", "Close the current page."),
)


def _kill_tree(pid: int | None) -> None:
    if not pid or pid <= 0:
        return
    _ACTIVE_PIDS.discard(pid)
    try:
        root = psutil.Process(pid)
        procs = root.children(recursive=True) + [root]
        for p in procs:
            try:
                p.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        _gone, alive = psutil.wait_procs(procs, timeout=2.0)
        for p in alive:
            try:
                p.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return


@atexit.register
def _cleanup_all() -> None:
    for pid in list(_ACTIVE_PIDS):
        _kill_tree(pid)


def find_playwright_mcp_cmd() -> list[str] | None:
    """探测本机可用的 @playwright/mcp 启动命令。"""
    direct = shutil.which("playwright-mcp")
    if direct:
        return [direct]
    npx = shutil.which("npx.cmd" if sys.platform == "win32" else "npx") or shutil.which("npx")
    if npx:
        # 避免使用 @latest 导致每次冷启动联网查询 npm registry；直接复用本地 npx 缓存。
        return [npx, "-y", "@playwright/mcp"]
    return None


def get_playwright_runtime_status() -> dict[str, Any]:
    cmd = find_playwright_mcp_cmd()
    node = shutil.which("node")
    return {"available": bool(cmd), "node": node, "command": cmd or []}


def warmup_playwright_mcp() -> dict[str, Any]:
    """快速探测 Node / @playwright/mcp 可用性（供桌面端预热按钮调用）。"""
    status = get_playwright_runtime_status()
    return {
        "ok": status["available"],
        **status,
        "message": "Playwright MCP 运行时就绪" if status["available"] else "未检测到 Node.js / npx，请先安装 Node.js",
    }


def inject_account_param(tool_def: dict[str, Any]) -> dict[str, Any]:
    """向转发的 browser_* 工具 Schema 注入必填参数 ``account``。"""
    out = copy.deepcopy(tool_def)
    schema = out.setdefault("inputSchema", {"type": "object", "properties": {}})
    props = schema.setdefault("properties", {})
    props["account"] = {
        "type": "string",
        "description": "Target Handoff isolated account ID, display label, or email.",
    }
    req = list(schema.get("required") or [])
    if "account" not in req:
        req.insert(0, "account")
    schema["required"] = req
    return out


class _ChildWorker:
    """单个账号对应的 @playwright/mcp stdio 子进程会话。"""

    def __init__(self, account_id: str, cdp_http: str, base_cmd: list[str]) -> None:
        self.account_id = account_id
        self.cdp_http = cdp_http
        self.base_cmd = base_cmd
        self.proc: asyncio.subprocess.Process | None = None
        self.last_used = time.monotonic()
        self._req_id = 0
        self._lock = asyncio.Lock()

    def is_alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def start(self) -> None:
        cmd = [*self.base_cmd, "--cdp-endpoint", self.cdp_http]
        kwargs: dict[str, Any] = {
            "stdin": asyncio.subprocess.PIPE,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.DEVNULL,
            "limit": 32 * 1024 * 1024,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = _CREATE_NO_WINDOW
        self.proc = await asyncio.create_subprocess_exec(*cmd, **kwargs)
        if self.proc.pid:
            _ACTIVE_PIDS.add(self.proc.pid)
        await self._rpc(
            "initialize",
            {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "handoff-mcp-pool", "version": "1.0.0"},
            },
        )
        await self._notify("notifications/initialized", {})

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        if not self.proc or not self.proc.stdin:
            return
        line = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False) + "\n"
        self.proc.stdin.write(line.encode("utf-8"))
        await self.proc.stdin.drain()

    async def _rpc(self, method: str, params: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
        if not self.proc or not self.proc.stdin or not self.proc.stdout:
            raise RuntimeError("Playwright MCP 子进程未启动")
        self._req_id += 1
        req_id = self._req_id
        line = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}, ensure_ascii=False) + "\n"
        self.proc.stdin.write(line.encode("utf-8"))
        await self.proc.stdin.drain()

        deadline = time.monotonic() + timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"Playwright MCP 调用 {method} 超时")
            raw = await asyncio.wait_for(self.proc.stdout.readline(), timeout=rem)
            if not raw:
                raise RuntimeError("Playwright MCP 子进程意外退出")
            try:
                msg = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if msg.get("id") == req_id:
                if "error" in msg:
                    err = msg["error"]
                    raise RuntimeError(err.get("message") if isinstance(err, dict) else str(err))
                return msg.get("result") or {}

    async def call_tool(self, tool_name: str, args: dict[str, Any], timeout: float = 90.0) -> dict[str, Any]:
        async with self._lock:
            if not self.is_alive():
                await self.start()
            self.last_used = time.monotonic()
            return await self._rpc("tools/call", {"name": tool_name, "arguments": args}, timeout=timeout)

    def close(self) -> None:
        if self.proc and self.proc.pid:
            _kill_tree(self.proc.pid)
        self.proc = None


class PlaywrightMCPPool:
    """管理多账号 @playwright/mcp 子进程池与空闲回收。"""

    def __init__(self) -> None:
        self._workers: dict[str, _ChildWorker] = {}
        self._cached_tools: list[dict[str, Any]] | None = None

    def get_tools_spec(self) -> list[dict[str, Any]]:
        """返回注入 ``account`` 参数后的 proxied 工具定义清单。"""
        if self._cached_tools is not None:
            return list(self._cached_tools)
        if not find_playwright_mcp_cmd():
            return []
        self._cached_tools = [
            inject_account_param(
                {
                    "name": name,
                    "description": desc,
                    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
                }
            )
            for name, desc in BUILTIN_TOOL_NAMES
        ]
        return list(self._cached_tools)

    def is_proxied_tool(self, name: str) -> bool:
        return name.startswith("browser_")

    async def call(self, account_id: str, cdp_http: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        base_cmd = find_playwright_mcp_cmd()
        if not base_cmd:
            raise RuntimeError("未检测到 Node.js / npx，无法启动 @playwright/mcp")
        self.evict_idle()
        worker = self._workers.get(account_id)
        if worker is None or worker.cdp_http != cdp_http or not worker.is_alive():
            if worker is not None:
                worker.close()
            worker = _ChildWorker(account_id, cdp_http, base_cmd)
            self._workers[account_id] = worker
        forwarded = {k: v for k, v in arguments.items() if k != "account"}
        return await worker.call_tool(tool_name, forwarded)

    def has_live_worker(self, account_id: str, cdp_http: str) -> bool:
        worker = self._workers.get(account_id)
        return worker is not None and worker.cdp_http == cdp_http and worker.is_alive()

    def evict_account(self, account_id: str) -> None:
        worker = self._workers.pop(account_id, None)
        if worker is not None:
            worker.close()

    def evict_idle(self) -> None:
        now = time.monotonic()
        stale = [aid for aid, w in self._workers.items() if (now - w.last_used) > _IDLE_TTL_SECONDS]
        for aid in stale:
            self.evict_account(aid)

    def close_all(self) -> None:
        for aid in list(self._workers.keys()):
            self.evict_account(aid)
