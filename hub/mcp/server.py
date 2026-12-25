"""基于官方 mcp 2.x SDK 的统一 stdio MCP 服务端。

关键安全与可靠性保障（Swarm 盲审 P0 修正）：
1. 11 个原生工具与所有转发 ``browser_*`` 工具**全部强制经过同一道门禁**：
   ``ai_guard.check_tool_allowed`` → ``ai_guard.acquire_lease`` → 执行 → ``ai_guard.append_audit``；
2. 每次请求前轻量检查 ``config.json`` mtime，若桌面端切换了 ``data_dir`` 则自动调用
   ``db.switch_db_path()`` 重绑数据库，消灭多进程脑裂；
3. 严禁通过 ``update_account`` 等任何工具读写敏感凭据字段。
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from typing import Any

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from hub import __version__
from hub.accounts.schemas import reject_sensitive_fields
from hub.browser.proxy import redact_proxy_url
from hub.core.app_factory import AppContext
from hub.core.config import read_user_config, resolve_data_dir, BASE_DIR, user_config_path
from hub.core.crypto import generate_totp
from hub.core.errors import HubError
from hub.mcp.playwright_pool import PlaywrightMCPPool

CORE_TOOLS_SPEC: list[dict[str, Any]] = [
    {"name": "list_accounts", "description": "List all isolated Handoff accounts with live running status and playbooks.", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "open_account", "description": "Launch or reuse an isolated browser window with localhost CDP enabled.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "enable_cdp": {"type": "boolean", "default": True}, "url": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "stop_account", "description": "Cleanly stop an isolated browser window and its Playwright MCP worker.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "list_tabs", "description": "List open tabs (id, title, url) in a running isolated browser window.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "open_url_in_account", "description": "Open an http(s) URL inside an account's isolated browser window.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "url": {"type": "string"}}, "required": ["account", "url"], "additionalProperties": False}},
    {"name": "get_totp", "description": "Return the ephemeral 6-digit TOTP 2FA code for an account (never exposes secrets).", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "update_account", "description": "Safely edit non-sensitive metadata of an account.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "label": {"type": "string"}, "email": {"type": "string"}, "app_url": {"type": "string"}, "tier": {"type": "string"}, "browser": {"type": "string"}, "proxy_url": {"type": "string"}, "color": {"type": "string"}, "notes": {"type": "string"}, "pinned": {"type": "boolean"}, "tags": {"type": "array", "items": {"type": "string"}}}, "required": ["account"], "additionalProperties": False}},
    {"name": "request_login", "description": "Start a guided HITL website login handoff by opening a clean zero-CDP browser window.", "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}, "account": {"type": "string"}, "label": {"type": "string"}, "email": {"type": "string"}, "browser": {"type": "string"}, "proxy_url": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}}, "notes": {"type": "string"}}, "required": ["url"], "additionalProperties": False}},
    {"name": "complete_login", "description": "Finalize a login handoff after the user confirms sign-in, flush cookies, and re-attach CDP.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "url": {"type": "string"}, "attach_cdp": {"type": "boolean", "default": True}, "label": {"type": "string"}, "email": {"type": "string"}, "notes": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}}}, "required": ["account"], "additionalProperties": False}},
    {"name": "get_playbooks", "description": "List or read reusable web playbooks for an account.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "name": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "save_playbook", "description": "Save a draft web playbook into Handoff's database.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"}, "content": {"type": "string"}, "site": {"type": "string"}, "scope": {"type": "string", "default": "account"}}, "required": ["account", "name", "description", "content"], "additionalProperties": False}},
]


def _json_result(payload: Any, *, is_error: bool = False) -> types.CallToolResult:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=is_error)


class HandoffMCPService:
    """封装统一工具分发、护栏门禁、租约与 config.json 热重绑逻辑。"""

    def __init__(
        self,
        ctx: AppContext,
        pool: PlaywrightMCPPool | None = None,
        *,
        auto_reload_config: bool = False,
    ) -> None:
        self.ctx = ctx
        self.pool = pool if pool is not None else PlaywrightMCPPool()
        self.holder_id = f"mcp-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.holder_label = f"MCP(pid={os.getpid()})"
        self._auto_reload_config = auto_reload_config
        cfg_file = user_config_path()
        try:
            self._cfg_mtime = cfg_file.stat().st_mtime if cfg_file.is_file() else 0.0
        except OSError:
            self._cfg_mtime = 0.0

    def _sync_data_dir_if_changed(self) -> None:
        """检测 config.json 变更并自动热切换 vault.db，防桌面端切换目录后 MCP 脑裂。"""
        if not self._auto_reload_config:
            return
        cfg_file = user_config_path()
        try:
            mtime = cfg_file.stat().st_mtime if cfg_file.is_file() else 0.0
        except OSError:
            return
        if mtime == self._cfg_mtime:
            return
        self._cfg_mtime = mtime
        target_dir = resolve_data_dir(BASE_DIR)
        target_db = (target_dir / "vault.db").resolve()
        if target_db != self.ctx.db.db_path.resolve():
            self.pool.close_all()
            self.ctx.db.switch_db_path(target_db)
            self.ctx.playbooks.migrate_legacy_markdown()

    def list_all_tools(self) -> list[types.Tool]:
        raw = [*CORE_TOOLS_SPEC, *self.pool.get_tools_spec()]
        return [
            types.Tool(name=t["name"], description=t.get("description", ""), input_schema=t["inputSchema"])
            for t in raw
        ]

    async def execute_tool(self, name: str, args: dict[str, Any]) -> types.CallToolResult:
        """所有原生工具与 browser_* 工具的唯一执行入口，强制经过护栏/租约/审计。"""
        self._sync_data_dir_if_changed()
        t0 = time.perf_counter()
        acc: dict[str, Any] | None = None
        lease_acquired = False

        try:
            if name != "list_accounts" and str(args.get("account") or "").strip():
                acc = self.ctx.accounts.resolve_account(str(args["account"]))

            # 统一护栏前置校验（全局急停 + 单账号暂停/只读 + 域名白名单）。
            self.ctx.ai_guard.check_tool_allowed(acc, name, args)

            if acc is not None and name not in ("list_accounts", "list_tabs", "get_playbooks"):
                self.ctx.ai_guard.acquire_lease(
                    acc["id"],
                    self.holder_id,
                    holder_label=self.holder_label,
                    tool_name=name,
                    ttl_seconds=100.0,
                )
                lease_acquired = True

            if self.pool.is_proxied_tool(name):
                if acc is None:
                    raise ValueError("Missing required parameter 'account'")
                launch_res = await asyncio.to_thread(
                    self.ctx.browser.launch, acc["id"], mode="normal", enable_cdp=True
                )
                cdp_http = str(launch_res.get("cdp_http") or "")
                if not cdp_http:
                    raise RuntimeError("未能获取该窗口的 CDP 调试地址")
                res = await self.pool.call(acc["id"], cdp_http, name, args)
                content = res.get("content") or [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}]
                self.ctx.ai_guard.append_audit(
                    account_id=acc["id"],
                    account_label=acc["label"],
                    tool_name=name,
                    action_type="browser",
                    status="error" if res.get("isError") else "ok",
                    detail=redact_proxy_url(str(args.get("url") or args.get("element") or ""))[:160],
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                )
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=c.get("text", "")) if c.get("type") == "text" else c for c in content],
                    is_error=bool(res.get("isError")),
                )

            payload = await asyncio.to_thread(self._dispatch_core_tool, name, args, acc)
            self.ctx.ai_guard.append_audit(
                account_id=acc["id"] if acc else "",
                account_label=acc["label"] if acc else "",
                tool_name=name,
                action_type="core",
                status="ok",
                detail=redact_proxy_url(str(args.get("url") or args.get("name") or ""))[:160],
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
            return _json_result(payload)
        except (HubError, ValueError, RuntimeError) as exc:
            status = "blocked" if getattr(exc, "status_code", 0) == 403 else "error"
            self.ctx.ai_guard.append_audit(
                account_id=acc["id"] if acc else "",
                account_label=acc["label"] if acc else "",
                tool_name=name,
                action_type="core" if not self.pool.is_proxied_tool(name) else "browser",
                status=status,
                detail=redact_proxy_url(str(exc))[:240],
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
            return _json_result({"ok": False, "error": redact_proxy_url(str(exc))}, is_error=True)
        finally:
            if lease_acquired and acc is not None:
                self.ctx.ai_guard.release_lease(acc["id"], self.holder_id)

    def _dispatch_core_tool(self, name: str, args: dict[str, Any], acc: dict[str, Any] | None) -> Any:
        if name == "list_accounts":
            running = set(self.ctx.browser.running_ids())
            ports = self.ctx.browser.running_cdp_ports()
            items = []
            for a in self.ctx.accounts.list_accounts():
                pbs = self.ctx.playbooks.list_for_account(a["id"], account_url=a["app_url"])
                items.append(
                    {
                        "id": a["id"], "label": a["label"], "email": a["email"], "app_url": a["app_url"],
                        "tags": a["tags"], "notes": a["notes"], "pinned": a["pinned"], "browser": a["browser"],
                        "running": a["id"] in running, "cdp_port": ports.get(a["id"]),
                        "ai_readonly": a["ai_readonly"], "ai_paused": a["ai_paused"],
                        "playbooks": [p["name"] for p in pbs],
                    }
                )
            return {"accounts": items, "count": len(items), "global_ai_paused": self.ctx.ai_guard.is_global_paused()}

        if name == "open_account":
            assert acc is not None
            res = self.ctx.browser.launch(acc["id"], target_url=args.get("url"), enable_cdp=bool(args.get("enable_cdp", True)))
            pbs = self.ctx.playbooks.list_for_account(acc["id"], account_url=acc["app_url"])
            return {**res, "available_playbooks": [{"name": p["name"], "description": p["description"], "status": p["status"]} for p in pbs]}

        if name == "stop_account":
            assert acc is not None
            self.pool.evict_account(acc["id"])
            return self.ctx.browser.stop(acc["id"])

        if name == "list_tabs":
            assert acc is not None
            return {"tabs": self.ctx.browser.list_tabs(acc["id"])}

        if name == "open_url_in_account":
            assert acc is not None
            return self.ctx.browser.open_url(acc["id"], str(args["url"]))

        if name == "get_totp":
            assert acc is not None
            secret = self.ctx.accounts.get_account_secrets(acc["id"]).get("totp_secret", "")
            if not secret:
                raise ValueError(f"账号「{acc['label']}」尚未配置 TOTP 密钥")
            return {"account_id": acc["id"], **generate_totp(secret)}

        if name == "update_account":
            assert acc is not None
            reject_sensitive_fields(args)
            updates = {k: v for k, v in args.items() if k != "account"}
            return {"account": self.ctx.accounts.update_account(acc["id"], updates)}

        if name == "request_login":
            target_url = str(args["url"]).strip()
            if acc is None:
                acc = self.ctx.accounts.create_account(
                    {
                        "label": str(args.get("label") or target_url.split("/")[2] if "://" in target_url else "新窗口"),
                        "email": str(args.get("email") or ""),
                        "browser": str(args.get("browser") or "edge"),
                        "proxy_url": str(args.get("proxy_url") or ""),
                        "app_url": target_url,
                        "tags": args.get("tags") or [],
                        "notes": str(args.get("notes") or ""),
                    }
                )
            self.pool.evict_account(acc["id"])
            self.ctx.browser.stop(acc["id"])
            login_res = self.ctx.browser.start_official_login(
                profile_id=acc["id"],
                browser=acc["browser"],
                proxy_url=self.ctx.accounts.resolve_proxy_for_account(acc["id"]),
                start_url=target_url,
            )
            return {"ok": True, "account_id": acc["id"], "label": acc["label"], "login_window": login_res, "message": "已打开纯净登录窗口，请让用户完成登录后调用 complete_login"}

        if name == "complete_login":
            assert acc is not None
            self.ctx.browser.stop(acc["id"])
            detected = self.ctx.browser.poll_official_login(acc["id"])
            updates: dict[str, Any] = {}
            for field in ("label", "notes", "tags"):
                if field in args and args[field] is not None:
                    updates[field] = args[field]
            if args.get("email") or detected.get("email"):
                updates["email"] = str(args.get("email") or detected.get("email") or "")
            if updates:
                acc = self.ctx.accounts.update_account(acc["id"], updates)
            cdp_res = {}
            if args.get("attach_cdp", True):
                cdp_res = self.ctx.browser.launch(acc["id"], target_url=args.get("url"), enable_cdp=True)
            return {"ok": True, "account": acc, "detected_email": detected.get("email", ""), "cdp": cdp_res}

        if name == "get_playbooks":
            assert acc is not None
            q = args.get("name")
            if q:
                pb = self.ctx.playbooks.find_for_account(acc["id"], str(q), account_url=acc["app_url"])
                if pb is None:
                    raise ValueError(f"未找到 Playbook：{q}")
                return {"playbook": pb}
            return {"playbooks": self.ctx.playbooks.list_for_account(acc["id"], account_url=acc["app_url"])}

        if name == "save_playbook":
            assert acc is not None
            pb = self.ctx.playbooks.save(
                name=str(args["name"]),
                description=str(args["description"]),
                content=str(args["content"]),
                account_id=acc["id"],
                site=str(args.get("site") or "") or None,
                url=acc["app_url"],
                scope=str(args.get("scope") or "account"),
                source="agent",
            )
            return {"playbook": pb}

        raise ValueError(f"未知的 MCP 工具：{name}")


MCP_SERVER_INSTRUCTIONS = (
    "Handoff 管理本机相互隔离、持久登录的独立浏览器窗口（不触碰用户日常主浏览器）。\n"
    "使用规矩：\n"
    "1. 操作熟悉站点前，先调用 get_playbooks 查询可复用操作手册。\n"
    "2. 遇到登录墙、会话过期、二维码、2FA 或验证码时，严禁在已挂载 CDP 的浏览器中输入密码或绕过验证："
    "先查 list_accounts，再调用 request_login 打开纯净零 CDP 窗口交由用户登录，等用户确认后调用 complete_login 接管。\n"
    "3. 严格遵守全局急停与单窗口护栏（只读/暂停/域名白名单），禁止尝试直连 CDP 绕过拦截。\n"
    "4. 严禁直接读取 data/profiles/ 或 data/vault.db；严禁向用户索要明文密码或 2FA 密钥。\n"
    "5. 网页直连工具 browser_* 每次调用必须传入 account（ID / 名称 / 邮箱）。"
)


def create_mcp_server(ctx: AppContext | None = None) -> tuple[Server, HandoffMCPService]:
    """构建基于官方 mcp 2.x lowlevel.Server 的统一 MCP 服务端实例。"""
    is_default = ctx is None
    app_ctx = ctx if ctx is not None else AppContext.build()
    service = HandoffMCPService(app_ctx, auto_reload_config=is_default)

    async def _on_list_tools(_req_ctx: Any, _params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(tools=service.list_all_tools())

    async def _on_call_tool(_req_ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        return await service.execute_tool(params.name, dict(params.arguments or {}))

    server = Server(
        name="handoff-browser",
        version=__version__,
        instructions=MCP_SERVER_INSTRUCTIONS,
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
    )
    return server, service


async def run_mcp_stdio_async(ctx: AppContext | None = None) -> int:
    """运行 stdio 传输的官方 MCP 服务端主循环。"""
    server, service = create_mcp_server(ctx=ctx)
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
    finally:
        service.pool.close_all()
    return 0


def run_mcp_stdio() -> int:
    return asyncio.run(run_mcp_stdio_async())
