"""Stateless multi-account Playwright MCP stdio proxy & subprocess pool.

Lazily spawns one official `@playwright/mcp` child process per Handoff account on
demand (`--cdp-endpoint http://127.0.0.1:<port>`), injects a required `account`
parameter into every proxied `browser_*` tool schema, strips `account` before
forwarding `tools/call`, and preserves full MCP responses (text, base64 images,
errors) verbatim.
"""

from __future__ import annotations

import asyncio
import atexit
import copy
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import hub.store as _store_mod
from hub.store import BASE_DIR, is_url_allowed_by_domains

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CACHE_TTL_SECONDS = 24 * 3600
_IDLE_TTL_SECONDS = 180.0
_BROWSER_IDLE_TTL_SECONDS = 300.0
_PROTOCOL_VERSION = "2024-11-05"
_READ_CHUNK_BYTES = 64 * 1024
_MAX_LINE_BYTES = 64 * 1024 * 1024  # screenshots / large snapshots can be several MB per JSON line
_DISCOVERY_RETRY_COOLDOWN_SECONDS = 30.0

_ACTIVE_PIDS: set[int] = set()

# Tools permitted while an account's isolated window has AI read-only guard enabled.
READONLY_ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "browser_navigate",
        "browser_navigate_back",
        "browser_snapshot",
        "browser_take_screenshot",
        "browser_console_messages",
        "browser_network_requests",
        "browser_tabs",
        "browser_wait_for",
        "browser_hover",
    }
)

_AUDIT_SAFE_ARG_KEYS: frozenset[str] = frozenset(
    {"url", "ref", "element", "selector", "index", "time", "level", "fullPage", "filename", "width", "height"}
)
_AUDIT_SENSITIVE_ARG_KEYS: frozenset[str] = frozenset(
    {"text", "value", "values", "password", "secret", "token", "code", "fields", "key", "keys", "cookie"}
)


def sanitize_tool_args_for_audit(arguments: dict[str, Any]) -> str:
    """Build a compact, non-sensitive summary of tool arguments (never logs input text/passwords/secrets)."""
    if not isinstance(arguments, dict):
        return ""
    parts: list[str] = []
    for k, v in arguments.items():
        if k == "account":
            continue
        low = str(k).lower()
        if low in _AUDIT_SENSITIVE_ARG_KEYS or any(s in low for s in ("pass", "secret", "token", "auth", "cookie")):
            parts.append(f"{k}=***")
            continue
        if k in _AUDIT_SAFE_ARG_KEYS or low in _AUDIT_SAFE_ARG_KEYS:
            val_str = str(v).strip().replace("\n", " ")
            if len(val_str) > 80:
                val_str = val_str[:77] + "..."
            parts.append(f"{k}={val_str}")
    return ", ".join(parts)[:200]


def _kill_process_tree(pid: int | None) -> None:
    """Forcefully terminate a child process and its entire process tree (zero orphan node.exe)."""
    if not pid or pid <= 0:
        return
    _ACTIVE_PIDS.discard(pid)
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=5,
                creationflags=_CREATE_NO_WINDOW,
            )
        except Exception:
            pass
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


@atexit.register
def _cleanup_remaining_pids() -> None:
    for pid in list(_ACTIVE_PIDS):
        _kill_process_tree(pid)


def _find_node_binary(name: str) -> str | None:
    """Locate `node` or `npx` on PATH or common Windows install locations (for minimal GUI PATH)."""
    if sys.platform == "win32":
        names = (f"{name}.cmd", f"{name}.exe", name) if name == "npx" else (f"{name}.exe", name)
    else:
        names = (name,)
    for candidate in names:
        found = shutil.which(candidate)
        if found:
            return found
    if sys.platform == "win32":
        search_dirs: list[Path] = []
        for env_key, rel in (
            ("NVM_SYMLINK", ""),
            ("ProgramFiles", "nodejs"),
            ("LOCALAPPDATA", r"Programs\nodejs"),
            ("USERPROFILE", r".volta\bin"),
            ("USERPROFILE", r"scoop\apps\nodejs\current"),
            ("USERPROFILE", r"scoop\apps\nodejs-lts\current"),
        ):
            base = os.environ.get(env_key, "").strip()
            if base:
                search_dirs.append(Path(base) / rel if rel else Path(base))
        for d in search_dirs:
            for candidate in names:
                p = d / candidate
                if p.is_file():
                    return str(p)
    return None


def _find_cached_npx_playwright_cli() -> Path | None:
    """Find an already-downloaded `@playwright/mcp/cli.js` inside npm's `_npx` cache for instant offline startup."""
    roots: list[Path] = []
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            roots.append(Path(local_app) / "npm-cache" / "_npx")
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            roots.append(Path(appdata) / "npm-cache" / "_npx")
    else:
        roots.append(Path.home() / ".npm" / "_npx")

    matches: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for entry in root.iterdir():
                cli_js = entry / "node_modules" / "@playwright" / "mcp" / "cli.js"
                if cli_js.is_file():
                    matches.append(cli_js)
        except OSError:
            continue
    if not matches:
        return None
    matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0]


def resolve_playwright_mcp_command(command_override: list[str] | None = None) -> list[str] | None:
    """Resolve the fastest local command to launch `@playwright/mcp` (avoiding npx cold-start when possible)."""
    if command_override is not None:
        return list(command_override) if command_override else None

    if os.environ.get("HANDOFF_DISABLE_PLAYWRIGHT_PROXY", "").strip().lower() in ("1", "true", "yes"):
        return None

    env_cmd = os.environ.get("HANDOFF_PLAYWRIGHT_MCP_CMD", "").strip()
    if env_cmd:
        try:
            parsed = json.loads(env_cmd)
            if isinstance(parsed, list) and parsed:
                return [str(x) for x in parsed]
        except Exception:
            parts = shlex.split(env_cmd, posix=(sys.platform != "win32"))
            if parts:
                return parts

    # 1. Prefer direct `node.exe <cli.js>` from local, global, or `_npx` cache (fastest, zero network)
    node_exe = _find_node_binary("node")
    if node_exe:
        candidates = [
            BASE_DIR / "node_modules" / "@playwright" / "mcp" / "cli.js",
        ]
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            if appdata:
                candidates.append(Path(appdata) / "npm" / "node_modules" / "@playwright" / "mcp" / "cli.js")
        else:
            candidates.extend(
                [
                    Path("/usr/local/lib/node_modules/@playwright/mcp/cli.js"),
                    Path.home() / ".npm-global" / "lib" / "node_modules" / "@playwright" / "mcp" / "cli.js",
                ]
            )
        cached_cli = _find_cached_npx_playwright_cli()
        if cached_cli is not None:
            candidates.append(cached_cli)
        for cli_js in candidates:
            if cli_js.exists():
                return [node_exe, str(cli_js)]

    # 2. Direct `playwright-mcp` binary on PATH
    direct_bin = shutil.which("playwright-mcp.cmd") if sys.platform == "win32" else shutil.which("playwright-mcp")
    if not direct_bin:
        direct_bin = shutil.which("playwright-mcp")
    if direct_bin:
        return [direct_bin]

    # 3. Fallback to npx.cmd / npx
    npx_exe = _find_node_binary("npx")
    if npx_exe:
        return [npx_exe, "-y", "@playwright/mcp@latest"]

    return None


def get_playwright_runtime_status() -> dict[str, Any]:
    """Inspect real local Node.js & `@playwright/mcp` readiness without blocking on network."""
    node_exe = _find_node_binary("node")
    npx_exe = _find_node_binary("npx")
    has_local_cli = False
    if node_exe:
        candidates = [BASE_DIR / "node_modules" / "@playwright" / "mcp" / "cli.js"]
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            if appdata:
                candidates.append(Path(appdata) / "npm" / "node_modules" / "@playwright" / "mcp" / "cli.js")
        else:
            candidates.extend(
                [
                    Path("/usr/local/lib/node_modules/@playwright/mcp/cli.js"),
                    Path.home() / ".npm-global" / "lib" / "node_modules" / "@playwright" / "mcp" / "cli.js",
                ]
            )
        cached_cli = _find_cached_npx_playwright_cli()
        if cached_cli is not None:
            candidates.append(cached_cli)
        has_local_cli = any(c.exists() for c in candidates)
    if not has_local_cli:
        direct_bin = shutil.which("playwright-mcp.cmd") if sys.platform == "win32" else shutil.which("playwright-mcp")
        if direct_bin or shutil.which("playwright-mcp"):
            has_local_cli = True

    cmd = resolve_playwright_mcp_command()
    if has_local_cli:
        mode = "ready"
    elif node_exe or npx_exe:
        mode = "needs_warmup"
    else:
        mode = "no_node"

    return {
        "ready": mode == "ready",
        "mode": mode,
        "has_node": bool(node_exe),
        "has_npx": bool(npx_exe),
        "has_local_cli": has_local_cli,
        "node_path": node_exe or "",
        "command": cmd or [],
    }


def warmup_playwright_mcp(timeout: float = 90.0) -> dict[str, Any]:
    """Pre-download `@playwright/mcp` into local npm/npx cache so future MCP calls start instantly."""
    status = get_playwright_runtime_status()
    if status["mode"] == "ready":
        return {"ok": True, "already_ready": True, "status": status, "message": "网页驱动已就绪，无需重复预热。"}
    if status["mode"] == "no_node":
        return {
            "ok": False,
            "status": status,
            "error": "未检测到 Node.js，请先安装 Node.js LTS (https://nodejs.org) 后再点击预热。",
        }
    npx_exe = _find_node_binary("npx")
    if not npx_exe:
        return {"ok": False, "status": status, "error": "未找到 npx 命令，请检查 Node.js 安装是否完整。"}
    try:
        proc = subprocess.run(
            [npx_exe, "-y", "@playwright/mcp@latest", "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "status": get_playwright_runtime_status(), "error": "预热超时，请检查网络连接或代理设置后重试。"}
    except Exception as exc:
        return {"ok": False, "status": get_playwright_runtime_status(), "error": f"预热失败：{exc}"}

    after = get_playwright_runtime_status()
    if proc.returncode == 0 and after["mode"] == "ready":
        return {
            "ok": True,
            "already_ready": False,
            "status": after,
            "message": "网页驱动 (@playwright/mcp) 已预热完成，后续可毫秒级启动。",
        }
    detail = (proc.stderr or proc.stdout or "").strip()[:300]
    return {
        "ok": False,
        "status": after,
        "error": f"预热未完成（退出码 {proc.returncode}）：{detail or '请检查网络后重试'}",
    }


# Built-in static snapshot of core official `@playwright/mcp` tools so `tools/list` responds in
# <10ms on cold start without blocking AI clients on `npx -y @playwright/mcp@latest` network fetch.
BUILTIN_PLAYWRIGHT_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "browser_navigate",
        "description": "Navigate to a URL in the active tab.",
        "inputSchema": {
            "type": "object",
            "properties": {"url": {"type": "string", "description": "The URL to navigate to"}},
            "required": ["url"],
        },
    },
    {
        "name": "browser_navigate_back",
        "description": "Go back to the previous page in browser history.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "browser_snapshot",
        "description": "Capture accessibility snapshot of the current page (preferred over screenshots for element refs).",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "browser_click",
        "description": "Perform click on a web page element identified by ref from browser_snapshot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "element": {"type": "string", "description": "Human-readable element description"},
                "ref": {"type": "string", "description": "Exact target element reference from the page snapshot"},
                "doubleClick": {"type": "boolean", "description": "Whether to perform a double click"},
                "button": {"type": "string", "description": "Button to click: left, right, or middle"},
            },
            "required": ["element", "ref"],
        },
    },
    {
        "name": "browser_type",
        "description": "Type text into an editable element.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "element": {"type": "string", "description": "Human-readable element description"},
                "ref": {"type": "string", "description": "Exact target element reference from the page snapshot"},
                "text": {"type": "string", "description": "Text to type into the element"},
                "submit": {"type": "boolean", "description": "Whether to submit entered text (press Enter after)"},
                "slowly": {"type": "boolean", "description": "Whether to type one character at a time"},
            },
            "required": ["element", "ref", "text"],
        },
    },
    {
        "name": "browser_fill_form",
        "description": "Fill multiple form fields at once.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fields": {
                    "type": "array",
                    "description": "Fields to fill in",
                    "items": {"type": "object"},
                }
            },
            "required": ["fields"],
        },
    },
    {
        "name": "browser_press_key",
        "description": "Press a key on the keyboard (e.g. Enter, Escape, ArrowDown).",
        "inputSchema": {
            "type": "object",
            "properties": {"key": {"type": "string", "description": "Name of the key to press"}},
            "required": ["key"],
        },
    },
    {
        "name": "browser_hover",
        "description": "Hover over an element on the page.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "element": {"type": "string", "description": "Human-readable element description"},
                "ref": {"type": "string", "description": "Exact target element reference from the page snapshot"},
            },
            "required": ["element", "ref"],
        },
    },
    {
        "name": "browser_select_option",
        "description": "Select an option in a dropdown.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "element": {"type": "string", "description": "Human-readable element description"},
                "ref": {"type": "string", "description": "Exact target element reference from the page snapshot"},
                "values": {"type": "array", "items": {"type": "string"}, "description": "Option values to select"},
            },
            "required": ["element", "ref", "values"],
        },
    },
    {
        "name": "browser_drag",
        "description": "Perform drag and drop between two elements.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "startElement": {"type": "string"},
                "startRef": {"type": "string"},
                "endElement": {"type": "string"},
                "endRef": {"type": "string"},
            },
            "required": ["startElement", "startRef", "endElement", "endRef"],
        },
    },
    {
        "name": "browser_take_screenshot",
        "description": "Take a screenshot of the current page or a specific element.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw": {"type": "boolean", "description": "Whether to return PNG instead of JPEG"},
                "filename": {"type": "string", "description": "File name to save the screenshot to"},
                "fullPage": {"type": "boolean", "description": "Capture full scrollable page"},
            },
            "required": [],
        },
    },
    {
        "name": "browser_evaluate",
        "description": "Evaluate JavaScript expression on page or element.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "function": {"type": "string", "description": "JavaScript function string to evaluate"},
                "element": {"type": "string"},
                "ref": {"type": "string"},
            },
            "required": ["function"],
        },
    },
    {
        "name": "browser_tabs",
        "description": "List, create, close, or select a browser tab.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "description": "Operation: list, new, close, or select"},
                "index": {"type": "number", "description": "Tab index for close or select"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "browser_wait_for",
        "description": "Wait for text to appear/disappear or a specified time to pass.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "time": {"type": "number", "description": "The time to wait in seconds"},
                "text": {"type": "string", "description": "The text to wait for"},
                "textGone": {"type": "string", "description": "The text to wait for to disappear"},
            },
            "required": [],
        },
    },
    {
        "name": "browser_handle_dialog",
        "description": "Handle a browser alert/confirm/prompt dialog.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "accept": {"type": "boolean", "description": "Whether to accept the dialog"},
                "promptText": {"type": "string", "description": "The text of the prompt in case of a prompt dialog"},
            },
            "required": ["accept"],
        },
    },
    {
        "name": "browser_file_upload",
        "description": "Upload one or multiple files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Absolute paths to upload"}
            },
            "required": [],
        },
    },
    {
        "name": "browser_console_messages",
        "description": "Returns all console messages.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "browser_network_requests",
        "description": "Returns all network requests since loading the page.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "browser_resize",
        "description": "Resize the browser window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "width": {"type": "number"},
                "height": {"type": "number"},
            },
            "required": ["width", "height"],
        },
    },
    {
        "name": "browser_close",
        "description": "Close the current page.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
]


def inject_account_param(tool_spec: dict[str, Any]) -> dict[str, Any]:
    """Deep-copy an official MCP tool spec and inject a required `account` parameter."""
    out = copy.deepcopy(tool_spec)
    schema = out.get("inputSchema")
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}, "required": []}
    props = schema.get("properties")
    if not isinstance(props, dict):
        props = {}
    props = {
        "account": {
            "type": "string",
            "description": "Target Handoff account ID, label (e.g. 'Work' or '抖音'), or email address.",
        },
        **props,
    }
    req = list(schema.get("required") or [])
    if "account" not in req:
        req.insert(0, "account")
    schema["type"] = "object"
    schema["properties"] = props
    schema["required"] = req
    out["inputSchema"] = schema
    return out


class _ChildMCPSession:
    """Async JSON-RPC 2.0 stdio client connected to a single child MCP server subprocess."""

    def __init__(self, cmd: list[str]) -> None:
        self.cmd = list(cmd)
        self.proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._next_id = 1
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._closed = False
        # Set once the stdout reader stops for any reason; the session is then unusable.
        self._reader_dead = False

    def is_alive(self) -> bool:
        return (
            (not self._closed)
            and (not self._reader_dead)
            and self.proc is not None
            and self.proc.returncode is None
        )

    async def start(self, timeout: float = 20.0) -> None:
        kwargs: dict[str, Any] = {
            "stdin": asyncio.subprocess.PIPE,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = _CREATE_NO_WINDOW
        self.proc = await asyncio.create_subprocess_exec(*self.cmd, **kwargs)
        if self.proc.pid:
            _ACTIVE_PIDS.add(self.proc.pid)
        self._reader_task = asyncio.create_task(self._read_loop())

        await self.request(
            "initialize",
            {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "handoff-mcp-proxy", "version": "1.0.0"},
            },
            timeout=timeout,
        )
        await self.notify("notifications/initialized", {})

    def _dispatch_line(self, raw: bytes) -> None:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            return
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            return
        req_id = msg.get("id")
        if isinstance(req_id, int) and req_id in self._pending:
            fut = self._pending.pop(req_id)
            if not fut.done():
                fut.set_result(msg)

    async def _read_loop(self) -> None:
        """Read newline-delimited JSON from the child in chunks (no 64KB StreamReader line limit)."""
        assert self.proc is not None and self.proc.stdout is not None
        stdout = self.proc.stdout
        buf = bytearray()
        failure = "Child MCP process exited unexpectedly."
        try:
            while True:
                chunk = await stdout.read(_READ_CHUNK_BYTES)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    nl = buf.find(b"\n")
                    if nl < 0:
                        break
                    raw = bytes(buf[:nl])
                    del buf[: nl + 1]
                    self._dispatch_line(raw)
                if len(buf) > _MAX_LINE_BYTES:
                    failure = f"Child MCP response exceeded {_MAX_LINE_BYTES // (1024 * 1024)} MB in a single message."
                    break
            if buf.strip() and len(buf) <= _MAX_LINE_BYTES:
                self._dispatch_line(bytes(buf))
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            failure = f"Child MCP stdout reader failed: {exc}"
        finally:
            self._reader_dead = True
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError(failure))
            self._pending.clear()
            # Never leave a live child process behind a dead reader (requests would hang until timeout).
            # Fire-and-forget (no await) so a concurrent close() cancelling this task cannot interrupt it.
            if not self._closed:
                proc = self.proc
                if proc is not None and proc.returncode is None and proc.pid:
                    try:
                        asyncio.get_running_loop().run_in_executor(None, _kill_process_tree, proc.pid)
                    except Exception:
                        pass

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if not self.is_alive() or self.proc is None or self.proc.stdin is None:
            raise ConnectionError("Child MCP process is not running.")
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            self.proc.stdin.write(data)
            await self.proc.stdin.drain()

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        await self._send_json(msg)

    async def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut
        try:
            await self._send_json(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": method,
                    "params": params if params is not None else {},
                }
            )
            resp = await asyncio.wait_for(fut, timeout=timeout)
        except Exception:
            self._pending.pop(req_id, None)
            raise

        if "error" in resp and resp["error"] is not None:
            err = resp["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise RuntimeError(f"Playwright MCP error: {msg}")
        return resp.get("result") or {}

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self.proc
        pid = proc.pid if proc is not None else None
        if proc is not None and proc.stdin is not None:
            try:
                proc.stdin.close()
            except Exception:
                pass
        if self._reader_task is not None and not self._reader_task.done():
            self._reader_task.cancel()
            try:
                await self._reader_task
            except (asyncio.CancelledError, Exception):
                pass
        if pid:
            await asyncio.to_thread(_kill_process_tree, pid)
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                pass


class _PooledSession:
    def __init__(self, account_id: str) -> None:
        self.account_id = account_id
        self.lock = asyncio.Lock()
        self.session: _ChildMCPSession | None = None
        self.cdp_port: int | None = None
        self.cdp_http: str = ""
        self.last_used: float = time.monotonic()


class PlaywrightMCPProxy:
    """Stateless multi-account router pooling one `@playwright/mcp` subprocess per account."""

    def __init__(
        self,
        command_override: list[str] | None = None,
        cache_path: Path | None = None,
        cache_ttl_seconds: float = _CACHE_TTL_SECONDS,
        idle_ttl_seconds: float = _IDLE_TTL_SECONDS,
        browser_idle_ttl_seconds: float = _BROWSER_IDLE_TTL_SECONDS,
        discovery_timeout: float = 30.0,
        use_builtin_fallback: bool | None = None,
        on_tools_changed: Callable[[], Any] | None = None,
    ) -> None:
        self._command_override = command_override
        self._explicit_cache_path = cache_path
        self._cache_ttl = float(cache_ttl_seconds)
        self._idle_ttl = float(idle_ttl_seconds)
        self._browser_idle_ttl = float(browser_idle_ttl_seconds)
        self._discovery_timeout = float(discovery_timeout)
        self._use_builtin_fallback = (command_override is None) if use_builtin_fallback is None else bool(use_builtin_fallback)
        self._on_tools_changed = on_tools_changed
        self._pool: dict[str, _PooledSession] = {}
        # Tracks ONLY browser windows spawned by MCP itself (reused=False) for graceful idle auto-close
        self._mcp_owned_browsers: dict[str, tuple[Any, float]] = {}
        self._tools_lock = asyncio.Lock()
        self._cached_injected_tools: list[dict[str, Any]] | None = None
        self._using_builtin_snapshot = False
        self._bg_refresh_task: asyncio.Task[None] | None = None
        self._proxied_tool_names: set[str] = set()
        # Monotonic timestamp of the last failed discovery; failures are retried after a short cooldown
        self._discovery_failed_at: float | None = None
        self._discovery_retry_cooldown = _DISCOVERY_RETRY_COOLDOWN_SECONDS
        self.holder_id = f"mcp-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.holder_label = f"MCP (PID {os.getpid()})"

    def set_holder_label(self, label: str) -> None:
        clean = str(label or "").strip()
        if clean:
            self.holder_label = clean[:64]

    def set_on_tools_changed(self, callback: Callable[[], Any] | None) -> None:
        self._on_tools_changed = callback

    @property
    def _cache_path(self) -> Path:
        if self._explicit_cache_path is not None:
            return self._explicit_cache_path
        return _store_mod.DATA_DIR / "playwright_mcp_tools_cache.json"

    def _get_base_cmd(self) -> list[str] | None:
        return resolve_playwright_mcp_command(self._command_override)

    def _load_disk_cache(self, cmd_key: str) -> list[dict[str, Any]] | None:
        try:
            if not self._cache_path.exists():
                return None
            data = json.loads(self._cache_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            if data.get("cmd_key") != cmd_key:
                return None
            cached_at = float(data.get("cached_at") or 0)
            if (time.time() - cached_at) > self._cache_ttl:
                return None
            tools = data.get("tools")
            if isinstance(tools, list) and tools:
                return tools
        except Exception:
            return None
        return None

    def _save_disk_cache(self, cmd_key: str, raw_tools: list[dict[str, Any]]) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._cache_path.with_suffix(".tmp")
            payload = {
                "cmd_key": cmd_key,
                "cached_at": time.time(),
                "tools": raw_tools,
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self._cache_path)
        except Exception:
            pass

    async def _probe_live_tools(self, base_cmd: list[str], cmd_key: str) -> list[dict[str, Any]] | None:
        session = _ChildMCPSession(base_cmd)
        try:
            await session.start(timeout=self._discovery_timeout)
            res = await session.request("tools/list", {}, timeout=self._discovery_timeout)
            tools = res.get("tools") if isinstance(res, dict) else None
            if isinstance(tools, list):
                raw_tools = [t for t in tools if isinstance(t, dict) and t.get("name")]
                if raw_tools:
                    self._save_disk_cache(cmd_key, raw_tools)
                    return raw_tools
        except Exception:
            return None
        finally:
            await session.close()
        return None

    async def _background_refresh_tools(self, base_cmd: list[str], cmd_key: str) -> None:
        raw_tools = await self._probe_live_tools(base_cmd, cmd_key)
        if not raw_tools:
            return
        injected = [inject_account_param(t) for t in raw_tools]
        new_names = {str(t["name"]) for t in injected if t.get("name")}
        changed = (new_names != self._proxied_tool_names) or self._using_builtin_snapshot
        self._cached_injected_tools = injected
        self._proxied_tool_names = new_names
        self._using_builtin_snapshot = False
        self._discovery_failed_at = None
        if changed and self._on_tools_changed is not None:
            try:
                maybe_coro = self._on_tools_changed()
                if asyncio.iscoroutine(maybe_coro):
                    await maybe_coro
            except Exception:
                pass

    async def get_tools(self) -> list[dict[str, Any]]:
        """Return account-injected official Playwright MCP tool specs (<10ms cold start).

        - Disk cache hit: returns real schema immediately (<10ms).
        - Cold start with Node/npx available and builtin fallback enabled: returns built-in static
          `browser_*` schema immediately (<5ms) and probes the live `@playwright/mcp` schema in
          the background, emitting `notifications/tools/list_changed` once refreshed.
        - No Node.js / npx: returns [] cleanly without hanging.
        """
        if self._cached_injected_tools is not None:
            return list(self._cached_injected_tools)
        if self._in_discovery_cooldown():
            return []

        async with self._tools_lock:
            if self._cached_injected_tools is not None:
                return list(self._cached_injected_tools)
            if self._in_discovery_cooldown():
                return []

            base_cmd = self._get_base_cmd()
            if not base_cmd:
                self._mark_discovery_failed()
                return []

            cmd_key = json.dumps(base_cmd)
            raw_tools = self._load_disk_cache(cmd_key)
            if raw_tools is not None:
                injected = [inject_account_param(t) for t in raw_tools]
                self._cached_injected_tools = injected
                self._proxied_tool_names = {str(t["name"]) for t in injected if t.get("name")}
                self._using_builtin_snapshot = False
                self._discovery_failed_at = None
                return list(injected)

            if self._use_builtin_fallback:
                injected = [inject_account_param(t) for t in BUILTIN_PLAYWRIGHT_TOOLS_SCHEMA]
                self._cached_injected_tools = injected
                self._proxied_tool_names = {str(t["name"]) for t in injected if t.get("name")}
                self._using_builtin_snapshot = True
                self._discovery_failed_at = None
                if self._bg_refresh_task is None or self._bg_refresh_task.done():
                    self._bg_refresh_task = asyncio.create_task(
                        self._background_refresh_tools(base_cmd, cmd_key)
                    )
                return list(injected)

            raw_tools = await self._probe_live_tools(base_cmd, cmd_key)
            if raw_tools is None:
                self._mark_discovery_failed()
                return []

            injected = [inject_account_param(t) for t in raw_tools]
            self._cached_injected_tools = injected
            self._proxied_tool_names = {str(t["name"]) for t in injected if t.get("name")}
            self._using_builtin_snapshot = False
            self._discovery_failed_at = None
            return list(injected)

    def _in_discovery_cooldown(self) -> bool:
        failed_at = self._discovery_failed_at
        return failed_at is not None and (time.monotonic() - failed_at) < self._discovery_retry_cooldown

    def _mark_discovery_failed(self) -> None:
        self._discovery_failed_at = time.monotonic()
        self._proxied_tool_names = set()

    def is_proxied_tool(self, tool_name: str) -> bool:
        return tool_name in self._proxied_tool_names

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        resolve_account_fn: Callable[[str], dict[str, Any]],
        launcher: Any,
        timeout: float = 90.0,
        audit_log_fn: Callable[..., Any] | None = None,
        lease_acquire_fn: Callable[..., tuple[bool, dict[str, Any]]] | None = None,
        lease_release_fn: Callable[[str, str | None], bool] | None = None,
    ) -> dict[str, Any]:
        """Route a proxied `browser_*` tool call to the account's lazy `@playwright/mcp` subprocess."""
        t0 = time.perf_counter()
        if not self._proxied_tool_names:
            await self.get_tools()

        account_query = str(arguments.get("account") or "").strip()
        if not account_query:
            raise ValueError("Missing required parameter 'account' (ID, label, or email).")

        # Live DB read so web-side AI pause / read-only guard takes effect immediately cross-process
        acc = resolve_account_fn(account_query)
        acc_id = str(acc["id"])
        acc_label = str(acc.get("label") or acc_id)
        action_type = "read" if tool_name in READONLY_ALLOWED_TOOLS else "write"
        audit_detail = sanitize_tool_args_for_audit(arguments)

        def _record_audit(status: str, detail_override: str | None = None) -> None:
            if audit_log_fn is None:
                return
            try:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                audit_log_fn(
                    acc_id,
                    acc_label,
                    tool_name,
                    action_type,
                    status,
                    detail=detail_override if detail_override is not None else audit_detail,
                    duration_ms=elapsed_ms,
                )
            except Exception:
                pass

        if acc.get("ai_paused"):
            _record_audit("blocked_paused")
            raise PermissionError(
                f"独立窗口「{acc_label}」已暂停 AI 接管，请在 Handoff 控制台恢复后重试"
            )

        if acc.get("ai_readonly") and tool_name not in READONLY_ALLOWED_TOOLS:
            _record_audit("blocked_readonly")
            raise PermissionError(
                f"独立窗口「{acc_label}」当前处于只读护栏模式，已拦截写操作 {tool_name}"
            )

        allowed_domains = str(acc.get("ai_allowed_domains") or "").strip()
        if allowed_domains and (
            tool_name == "browser_navigate"
            or (tool_name == "browser_tabs" and arguments.get("url"))
        ):
            target_url = str(arguments.get("url") or "").strip()
            allowed_ok, target_host = is_url_allowed_by_domains(target_url, allowed_domains)
            if not allowed_ok:
                _record_audit("blocked_domain", f"host={target_host} allowed={allowed_domains}")
                raise PermissionError(
                    f"独立窗口「{acc_label}」域名白名单已拦截访问 {target_host}（仅允许：{allowed_domains}）"
                )

        lease_acquired = False
        if lease_acquire_fn is not None:
            ok_lease, lease_info = lease_acquire_fn(
                acc_id,
                self.holder_id,
                holder_label=self.holder_label,
                tool_name=tool_name,
                ttl_sec=max(30.0, float(timeout or 90.0) + 10.0),
            )
            if not ok_lease:
                other_holder = str(lease_info.get("holder_label") or lease_info.get("holder_id") or "其他 AI 会话")
                other_tool = str(lease_info.get("tool_name") or "操作中")
                _record_audit("blocked_lease", f"占用方={other_holder} ({other_tool})")
                raise PermissionError(
                    f"独立窗口「{acc_label}」正被另一个 AI 会话占用（{other_holder} · {other_tool}），请稍后重试或在 Handoff 控制台强制释放"
                )
            lease_acquired = True

        try:
            base_cmd = self._get_base_cmd()
            if not base_cmd:
                _record_audit("error", "Playwright MCP unavailable")
                raise RuntimeError("Playwright MCP is not available on this machine (Node.js / npx not found).")

            forwarded_args = {k: v for k, v in arguments.items() if k != "account"}

            pooled = self._pool.get(acc_id)
            if pooled is None:
                pooled = _PooledSession(acc_id)
                self._pool[acc_id] = pooled

            try:
                async with pooled.lock:
                    launch_res = await asyncio.to_thread(launcher.launch, acc_id, mode="normal", enable_cdp=True)
                    now = time.monotonic()
                    if not launch_res.get("reused"):
                        self._mcp_owned_browsers[acc_id] = (launcher, now)
                    elif acc_id in self._mcp_owned_browsers:
                        self._mcp_owned_browsers[acc_id] = (launcher, now)
                    cdp_port = int(launch_res.get("cdp_port") or 0)
                    cdp_http = str(launch_res.get("cdp_http") or (f"http://127.0.0.1:{cdp_port}" if cdp_port else ""))
                    if not cdp_http:
                        raise RuntimeError(f"Failed to obtain CDP endpoint for account '{acc_label}'.")

                    for attempt in range(2):
                        need_spawn = (
                            pooled.session is None
                            or not pooled.session.is_alive()
                            or pooled.cdp_port != cdp_port
                            or pooled.cdp_http != cdp_http
                        )
                        if need_spawn:
                            if pooled.session is not None:
                                await pooled.session.close()
                                pooled.session = None
                            child_cmd = [*base_cmd, "--cdp-endpoint", cdp_http]
                            session = _ChildMCPSession(child_cmd)
                            await session.start(timeout=20.0)
                            pooled.session = session
                            pooled.cdp_port = cdp_port
                            pooled.cdp_http = cdp_http

                        assert pooled.session is not None
                        pooled.last_used = time.monotonic()
                        try:
                            result = await pooled.session.request(
                                "tools/call",
                                {"name": tool_name, "arguments": forwarded_args},
                                timeout=timeout,
                            )
                            pooled.last_used = time.monotonic()
                            _record_audit("ok")
                            return result
                        except (ConnectionError, BrokenPipeError, EOFError, OSError):
                            await pooled.session.close()
                            pooled.session = None
                            if attempt == 1:
                                raise
            except Exception as exc:
                _record_audit("error", str(exc)[:180])
                raise

            _record_audit("error", "forward failed")
            raise RuntimeError(f"Failed to forward tool '{tool_name}' to account '{acc_label}'.")
        finally:
            if lease_acquired and lease_release_fn is not None:
                try:
                    lease_release_fn(acc_id, self.holder_id)
                except Exception:
                    pass

    async def close_account(self, account_id: str) -> None:
        """Close only the pooled MCP child process for account_id (never touches the browser)."""
        self._mcp_owned_browsers.pop(account_id, None)
        pooled = self._pool.pop(account_id, None)
        if pooled is None:
            return
        async with pooled.lock:
            if pooled.session is not None:
                await pooled.session.close()
                pooled.session = None

    async def reap_idle_sessions(self) -> int:
        """Close idle MCP child processes (>3m) and gracefully close idle MCP-spawned browsers (>5m)."""
        now = time.monotonic()
        reaped = 0
        for acc_id in list(self._pool.keys()):
            pooled = self._pool.get(acc_id)
            if pooled is None:
                continue
            if (now - pooled.last_used) > self._idle_ttl and not pooled.lock.locked():
                pooled_obj = self._pool.pop(acc_id, None)
                if pooled_obj is not None:
                    async with pooled_obj.lock:
                        if pooled_obj.session is not None:
                            await pooled_obj.session.close()
                            pooled_obj.session = None
                    reaped += 1

        # Gracefully close ONLY background browsers that MCP itself launched (never user-opened ones)
        # and synchronously tear down their paired Node MCP worker.
        for acc_id, (launcher_obj, last_used) in list(self._mcp_owned_browsers.items()):
            pooled = self._pool.get(acc_id)
            if pooled is not None and pooled.lock.locked():
                continue
            if (now - last_used) > self._browser_idle_ttl:
                self._mcp_owned_browsers.pop(acc_id, None)
                await self.close_account(acc_id)
                close_fn = getattr(launcher_obj, "graceful_close_cdp", None)
                if callable(close_fn):
                    try:
                        await asyncio.to_thread(close_fn, acc_id)
                    except Exception:
                        pass
        return reaped

    async def close_all(self) -> None:
        """Terminate all pooled MCP child processes cleanly."""
        if self._bg_refresh_task is not None and not self._bg_refresh_task.done():
            self._bg_refresh_task.cancel()
            try:
                await self._bg_refresh_task
            except (asyncio.CancelledError, Exception):
                pass
        for acc_id in list(self._pool.keys()):
            await self.close_account(acc_id)
