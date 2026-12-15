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
from pathlib import Path
from typing import Any, Callable

import hub.store as _store_mod
from hub.store import BASE_DIR

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CACHE_TTL_SECONDS = 24 * 3600
_IDLE_TTL_SECONDS = 180.0
_BROWSER_IDLE_TTL_SECONDS = 300.0
_PROTOCOL_VERSION = "2024-11-05"
_READ_CHUNK_BYTES = 64 * 1024
_MAX_LINE_BYTES = 64 * 1024 * 1024  # screenshots / large snapshots can be several MB per JSON line
_DISCOVERY_RETRY_COOLDOWN_SECONDS = 30.0

_ACTIVE_PIDS: set[int] = set()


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
    ) -> None:
        self._command_override = command_override
        self._explicit_cache_path = cache_path
        self._cache_ttl = float(cache_ttl_seconds)
        self._idle_ttl = float(idle_ttl_seconds)
        self._browser_idle_ttl = float(browser_idle_ttl_seconds)
        self._discovery_timeout = float(discovery_timeout)
        self._pool: dict[str, _PooledSession] = {}
        # Tracks ONLY browser windows spawned by MCP itself (reused=False) for graceful idle auto-close
        self._mcp_owned_browsers: dict[str, tuple[Any, float]] = {}
        self._tools_lock = asyncio.Lock()
        self._cached_injected_tools: list[dict[str, Any]] | None = None
        self._proxied_tool_names: set[str] = set()
        # Monotonic timestamp of the last failed discovery; failures are retried after a short cooldown
        self._discovery_failed_at: float | None = None
        self._discovery_retry_cooldown = _DISCOVERY_RETRY_COOLDOWN_SECONDS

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

    async def get_tools(self) -> list[dict[str, Any]]:
        """Return account-injected official Playwright MCP tool specs (cached for <10ms startup).

        Successful discovery is cached for the process lifetime. A failed discovery (Node/npx missing,
        cold-start timeout, crash) is NOT cached permanently: it returns [] and is retried after a
        short cooldown so a slow first-run `npx` download does not hide browser tools forever.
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
            if raw_tools is None:
                session = _ChildMCPSession(base_cmd)
                try:
                    await session.start(timeout=self._discovery_timeout)
                    res = await session.request("tools/list", {}, timeout=self._discovery_timeout)
                    tools = res.get("tools") if isinstance(res, dict) else None
                    if isinstance(tools, list):
                        raw_tools = [t for t in tools if isinstance(t, dict) and t.get("name")]
                        if raw_tools:
                            self._save_disk_cache(cmd_key, raw_tools)
                    else:
                        raw_tools = None
                except Exception:
                    # Graceful degradation: keep core Handoff tools working even if Node/npx fails
                    raw_tools = None
                finally:
                    await session.close()

            if raw_tools is None:
                self._mark_discovery_failed()
                return []

            injected = [inject_account_param(t) for t in raw_tools]
            self._cached_injected_tools = injected
            self._proxied_tool_names = {str(t["name"]) for t in injected if t.get("name")}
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
    ) -> dict[str, Any]:
        """Route a proxied `browser_*` tool call to the account's lazy `@playwright/mcp` subprocess."""
        if not self._proxied_tool_names:
            await self.get_tools()

        base_cmd = self._get_base_cmd()
        if not base_cmd:
            raise RuntimeError("Playwright MCP is not available on this machine (Node.js / npx not found).")

        account_query = str(arguments.get("account") or "").strip()
        if not account_query:
            raise ValueError("Missing required parameter 'account' (ID, label, or email).")

        acc = resolve_account_fn(account_query)
        acc_id = str(acc["id"])
        forwarded_args = {k: v for k, v in arguments.items() if k != "account"}

        launch_res = await asyncio.to_thread(launcher.launch, acc_id, mode="normal", enable_cdp=True)
        now = time.monotonic()
        if not launch_res.get("reused"):
            self._mcp_owned_browsers[acc_id] = (launcher, now)
        elif acc_id in self._mcp_owned_browsers:
            self._mcp_owned_browsers[acc_id] = (launcher, now)
        cdp_port = int(launch_res.get("cdp_port") or 0)
        cdp_http = str(launch_res.get("cdp_http") or (f"http://127.0.0.1:{cdp_port}" if cdp_port else ""))
        if not cdp_http:
            raise RuntimeError(f"Failed to obtain CDP endpoint for account '{acc['label']}'.")

        pooled = self._pool.get(acc_id)
        if pooled is None:
            pooled = _PooledSession(acc_id)
            self._pool[acc_id] = pooled

        async with pooled.lock:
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
                    return result
                except (ConnectionError, BrokenPipeError, EOFError, OSError):
                    await pooled.session.close()
                    pooled.session = None
                    if attempt == 1:
                        raise

        raise RuntimeError(f"Failed to forward tool '{tool_name}' to account '{acc['label']}'.")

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
        for acc_id in list(self._pool.keys()):
            await self.close_account(acc_id)
