"""Zero-dependency pure-Python MCP (Model Context Protocol) JSON-RPC 2.0 stdio server.

Exposes all isolated Google Account Hub browser profiles and 2FA codes through a single
unified MCP server (`ghub mcp-server` / `python -m hub.mcp_server`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any, TextIO
import urllib.error
from urllib.parse import quote, urlparse
import urllib.request

from hub.launcher import BrowserLauncher
from hub.store import VaultStore

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {
    "name": "handoff-browser",
    "version": "1.0.0",
}

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "list_accounts",
        "description": (
            "List all configured isolated Google browser accounts along with live running state, "
            "localhost CDP port, and resolved proxy."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "open_account",
        "description": (
            "Launch or reuse an isolated browser profile by account ID, label, or email. "
            "Enables localhost-only CDP remote debugging by default and returns CDP endpoints."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "account": {
                    "type": "string",
                    "description": "Account ID, label, or email address.",
                },
                "enable_cdp": {
                    "type": "boolean",
                    "description": "Whether to enable localhost-only CDP debugging (default: true).",
                    "default": True,
                },
                "url": {
                    "type": "string",
                    "description": "Optional http(s) URL to open when launching the browser.",
                },
            },
            "required": ["account"],
            "additionalProperties": False,
        },
    },
    {
        "name": "stop_account",
        "description": "Cleanly close the isolated browser process(es) for the specified account.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account": {
                    "type": "string",
                    "description": "Account ID, label, or email address.",
                },
            },
            "required": ["account"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_tabs",
        "description": (
            "List open page tabs (id, title, url) in a running account's isolated browser via "
            "its localhost CDP endpoint."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "account": {
                    "type": "string",
                    "description": "Account ID, label, or email address.",
                },
            },
            "required": ["account"],
            "additionalProperties": False,
        },
    },
    {
        "name": "open_url_in_account",
        "description": (
            "Ensure the specified account's isolated browser is running with CDP and open a URL "
            "in a new tab (or on launch)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "account": {
                    "type": "string",
                    "description": "Account ID, label, or email address.",
                },
                "url": {
                    "type": "string",
                    "description": "Target http:// or https:// URL to open.",
                },
            },
            "required": ["account", "url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_totp",
        "description": (
            "Return the live 6-digit TOTP 2FA code and remaining validity seconds for an account. "
            "Never returns raw TOTP secrets or passwords."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "account": {
                    "type": "string",
                    "description": "Account ID, label, or email address.",
                },
            },
            "required": ["account"],
            "additionalProperties": False,
        },
    },
]


def _resolve_ghub_command(ghub_cmd: str | None = None) -> str:
    """Resolve the best command path for invoking `handoff`."""
    if ghub_cmd and ghub_cmd.strip():
        return ghub_cmd.strip()
    found = shutil.which("handoff")
    if found:
        return "handoff"
    exe_name = "handoff.exe" if os.name == "nt" else "handoff"
    sibling = Path(sys.executable).resolve().parent / exe_name
    if sibling.exists():
        return str(sibling)
    return "handoff"


def build_unified_mcp_snippets(ghub_cmd: str | None = None) -> dict[str, Any]:
    """Return ready-to-paste unified MCP server configs for Claude Code, Cursor, and Antigravity."""
    cmd = _resolve_ghub_command(ghub_cmd)
    quoted_cmd = f'"{cmd}"' if (" " in cmd and not (cmd.startswith('"') and cmd.endswith('"'))) else cmd
    args = ["mcp-server"]

    mcp_entry = {
        "mcpServers": {
            "handoff": {
                "command": cmd,
                "args": args,
            }
        }
    }
    json_config = json.dumps(mcp_entry, indent=2, ensure_ascii=False)

    project_root = Path(__file__).resolve().parent.parent
    local_skill_dir = project_root / "skills" / "handoff"

    return {
        "server_name": "handoff",
        "command": cmd,
        "args": args,
        "tools": [
            {"name": t["name"], "description": t["description"]}
            for t in TOOLS_SPEC
        ],
        "claude_code": f"claude mcp add handoff -- {quoted_cmd} mcp-server",
        "cursor_json": json_config,
        "antigravity_json": json_config,
        "skill": {
            "local_cmd": f'npx skills add "{project_root}"',
            "github_cmd": "npx skills add kyoron2/handoff-browser",
            "local_skill_dir": str(local_skill_dir),
        },
    }


def _resolve_account(store: VaultStore, query: str) -> dict[str, Any]:
    """Resolve an account by exact ID, case-insensitive label/email, or unique prefix."""
    q = (query or "").strip()
    if not q:
        raise ValueError("Missing required parameter 'account' (ID, label, or email).")

    accounts = store.list_accounts()
    for acc in accounts:
        if acc["id"] == q:
            return acc

    q_low = q.lower()
    for acc in accounts:
        if acc["label"].lower() == q_low or acc["email"].lower() == q_low:
            return acc

    matches = [
        acc
        for acc in accounts
        if acc["id"].startswith(q) or acc["label"].lower().startswith(q_low)
    ]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(f"{m['label']} ({m['id']})" for m in matches)
        raise ValueError(f"Ambiguous account '{q}'. Matches: {names}")
    raise ValueError(f"Account '{q}' not found.")


def _validate_http_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ValueError("Missing required parameter 'url'.")
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid URL '{raw}': must be an http:// or https:// URL.")
    return raw


def _cdp_get_json(url: str, timeout: float = 3.0, method: str = "GET") -> Any:
    """Perform a localhost-only CDP HTTP request bypassing any system proxy."""
    req = urllib.request.Request(url, method=method)
    with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
        return json.loads(raw) if raw.strip() else None


class MCPServer:
    """Pure-Python MCP JSON-RPC 2.0 server backed by VaultStore and BrowserLauncher."""

    def __init__(
        self,
        store: VaultStore | None = None,
        launcher: BrowserLauncher | None = None,
    ) -> None:
        self.store = store or VaultStore()
        self.launcher = launcher or BrowserLauncher(self.store)

    # ── Tool implementations ─────────────────────────────────────────────────

    def _tool_list_accounts(self, _args: dict[str, Any]) -> dict[str, Any]:
        accounts = self.store.list_accounts()
        running = set(self.launcher.running_ids())
        cdp_ports = self.launcher.running_cdp_ports()
        items = []
        for acc in accounts:
            cport = cdp_ports.get(acc["id"])
            proxy = self.launcher._resolve_proxy(acc) or "direct"
            items.append(
                {
                    "id": acc["id"],
                    "label": acc["label"],
                    "email": acc["email"],
                    "tier": acc["tier"],
                    "browser": acc["browser"],
                    "running": acc["id"] in running,
                    "cdp_port": cport,
                    "proxy": proxy,
                }
            )
        return {"accounts": items, "count": len(items)}

    def _tool_open_account(self, args: dict[str, Any]) -> dict[str, Any]:
        acc = _resolve_account(self.store, str(args.get("account") or ""))
        enable_cdp = True if "enable_cdp" not in args else bool(args["enable_cdp"])
        url_arg = args.get("url")
        target_url = _validate_http_url(str(url_arg)) if url_arg else None
        res = self.launcher.launch(
            acc["id"],
            mode="normal",
            target_url=target_url,
            enable_cdp=enable_cdp,
        )
        return {
            "account_id": acc["id"],
            "label": acc["label"],
            "email": acc["email"],
            "reused": bool(res.get("reused", False)),
            "cdp_http": res.get("cdp_http") or "",
            "cdp_ws": res.get("cdp_ws") or "",
            "cdp_port": res.get("cdp_port"),
            "proxy": res.get("proxy") or "",
            "message": res.get("message") or "",
        }

    def _tool_stop_account(self, args: dict[str, Any]) -> dict[str, Any]:
        acc = _resolve_account(self.store, str(args.get("account") or ""))
        res = self.launcher.stop(acc["id"])
        return {
            "ok": bool(res.get("ok", True)),
            "stopped": bool(res.get("stopped", False)),
            "account_id": acc["id"],
            "label": acc["label"],
            "email": acc["email"],
        }

    def _tool_list_tabs(self, args: dict[str, Any]) -> dict[str, Any]:
        acc = _resolve_account(self.store, str(args.get("account") or ""))
        cdp = self.launcher.get_cdp_info(acc["id"], force=True)
        if not cdp or not cdp.get("cdp_port"):
            raise RuntimeError(
                f"Account '{acc['label']}' is not running with CDP enabled. "
                "Call open_account with enable_cdp=true first."
            )
        port = int(cdp["cdp_port"])
        try:
            targets = _cdp_get_json(f"http://127.0.0.1:{port}/json/list", timeout=3.0)
        except Exception as exc:
            raise RuntimeError(f"Failed to query CDP tabs on 127.0.0.1:{port}: {exc}") from exc

        tabs = []
        if isinstance(targets, list):
            for item in targets:
                if not isinstance(item, dict):
                    continue
                if item.get("type", "page") != "page":
                    continue
                tabs.append(
                    {
                        "id": str(item.get("id") or ""),
                        "title": str(item.get("title") or ""),
                        "url": str(item.get("url") or ""),
                    }
                )
        return {
            "account_id": acc["id"],
            "label": acc["label"],
            "cdp_port": port,
            "tabs": tabs,
        }

    def _tool_open_url_in_account(self, args: dict[str, Any]) -> dict[str, Any]:
        acc = _resolve_account(self.store, str(args.get("account") or ""))
        url = _validate_http_url(str(args.get("url") or ""))
        cdp = self.launcher.get_cdp_info(acc["id"], force=True)

        if cdp and cdp.get("cdp_port"):
            port = int(cdp["cdp_port"])
            endpoint = f"http://127.0.0.1:{port}/json/new?{quote(url, safe='')}"
            tab_info: dict[str, Any] | None = None
            for method in ("PUT", "GET"):
                try:
                    data = _cdp_get_json(endpoint, timeout=3.0, method=method)
                    if isinstance(data, dict):
                        tab_info = {
                            "id": str(data.get("id") or ""),
                            "title": str(data.get("title") or ""),
                            "url": str(data.get("url") or url),
                        }
                        break
                except urllib.error.HTTPError as exc:
                    if exc.code == 405 and method == "PUT":
                        continue
                    break
                except Exception:
                    break
            if tab_info is not None:
                return {
                    "account_id": acc["id"],
                    "label": acc["label"],
                    "url": url,
                    "cdp_port": port,
                    "cdp_http": f"http://127.0.0.1:{port}",
                    "tab": tab_info,
                    "method": "cdp_new_tab",
                }

        res = self.launcher.launch(
            acc["id"],
            mode="normal",
            target_url=url,
            enable_cdp=True,
        )
        return {
            "account_id": acc["id"],
            "label": acc["label"],
            "url": url,
            "cdp_port": res.get("cdp_port"),
            "cdp_http": res.get("cdp_http") or "",
            "cdp_ws": res.get("cdp_ws") or "",
            "method": "launch",
        }

    def _tool_get_totp(self, args: dict[str, Any]) -> dict[str, Any]:
        acc = _resolve_account(self.store, str(args.get("account") or ""))
        if not acc.get("has_totp") or not acc.get("totp"):
            raise ValueError(f"Account '{acc['label']}' does not have a TOTP 2FA secret configured.")
        totp = acc["totp"]
        code = str(totp.get("code") or "")
        if not code or code == "ERR":
            raise RuntimeError(f"Unable to generate TOTP code for account '{acc['label']}'.")
        return {
            "account_id": acc["id"],
            "label": acc["label"],
            "email": acc["email"],
            "code": code,
            "remaining": int(totp.get("remaining") or 0),
            "period": int(totp.get("period") or 30),
        }

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Dispatch an MCP tool call by name."""
        handlers = {
            "list_accounts": self._tool_list_accounts,
            "open_account": self._tool_open_account,
            "stop_account": self._tool_stop_account,
            "list_tabs": self._tool_list_tabs,
            "open_url_in_account": self._tool_open_url_in_account,
            "get_totp": self._tool_get_totp,
        }
        handler = handlers.get(name)
        if handler is None:
            raise KeyError(f"Unknown tool: {name}")
        return handler(arguments if isinstance(arguments, dict) else {})

    # ── JSON-RPC 2.0 protocol handling ───────────────────────────────────────

    @staticmethod
    def _error_response(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message},
        }

    def handle_message(self, msg: Any) -> dict[str, Any] | None:
        """Process a single decoded JSON-RPC 2.0 message. Returns None for notifications."""
        if not isinstance(msg, dict):
            return self._error_response(None, -32600, "Invalid Request: expected JSON object.")

        req_id = msg.get("id")
        is_notification = "id" not in msg
        method = msg.get("method")
        params = msg.get("params") or {}

        if not isinstance(method, str) or not method:
            if is_notification:
                return None
            return self._error_response(req_id, -32600, "Invalid Request: missing 'method'.")

        # Notifications do not receive responses per JSON-RPC 2.0
        if method == "notifications/initialized" or method.startswith("notifications/"):
            return None

        if method == "initialize":
            client_version = params.get("protocolVersion") if isinstance(params, dict) else None
            version = str(client_version) if isinstance(client_version, str) and client_version else PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": version,
                    "capabilities": {
                        "tools": {"listChanged": False},
                    },
                    "serverInfo": dict(SERVER_INFO),
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": TOOLS_SPEC},
            }

        if method == "tools/call":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return self._error_response(req_id, -32602, "Invalid params: 'name' is required.")
            tool_name = params["name"]
            tool_args = params.get("arguments") or {}
            if not isinstance(tool_args, dict):
                return self._error_response(req_id, -32602, "Invalid params: 'arguments' must be an object.")
            try:
                result = self.call_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(result, ensure_ascii=False, indent=2),
                            }
                        ],
                        "isError": False,
                    },
                }
            except KeyError as exc:
                return self._error_response(req_id, -32602, str(exc))
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": f"Error: {exc}"},
                        ],
                        "isError": True,
                    },
                }

        if is_notification:
            return None
        return self._error_response(req_id, -32601, f"Method not found: {method}")

    def serve(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
        """Run the newline-delimited JSON-RPC 2.0 stdio loop until EOF."""
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout

        def _write(payload: dict[str, Any]) -> None:
            out_stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
            out_stream.flush()

        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                _write(self._error_response(None, -32700, f"Parse error: {exc}"))
                continue

            try:
                resp = self.handle_message(msg)
            except Exception as exc:
                req_id = msg.get("id") if isinstance(msg, dict) else None
                resp = self._error_response(req_id, -32603, f"Internal error: {exc}")

            if resp is not None:
                _write(resp)

        return 0


def run_mcp_server(
    store: VaultStore | None = None,
    launcher: BrowserLauncher | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Entry point for `ghub mcp-server` and `python -m hub.mcp_server`."""
    server = MCPServer(store=store, launcher=launcher)
    return server.serve(stdin=stdin, stdout=stdout)


if __name__ == "__main__":
    raise SystemExit(run_mcp_server())
