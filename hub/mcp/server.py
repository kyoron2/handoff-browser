"""基于官方 mcp 2.x SDK 的统一 stdio MCP 服务端。

关键安全与可靠性保障（Swarm 盲审 P0 修正）：
1. 所有原生工具与转发 ``browser_*`` 工具**全部强制经过同一道门禁**：
   ``ai_guard.check_tool_allowed`` → ``ai_guard.acquire_lease`` → 执行 → ``ai_guard.append_audit``；
2. 每次请求前轻量检查 ``config.json`` mtime，若桌面端切换了 ``data_dir`` 则自动调用
   ``db.switch_db_path()`` 重绑数据库，消灭多进程脑裂；
3. 严禁通过任何 MCP 工具读写敏感凭据字段或修改 AI 护栏开关。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from typing import Any

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from hub import __version__
from hub.browser.proxy import redact_proxy_url
from hub.core.config import BASE_DIR, resolve_data_dir, user_config_path
from hub.core.context import AppContext
from hub.core.errors import HubError
from hub.mcp.cdp_screenshot import capture_cdp_screenshot
from hub.mcp.core_tools import CORE_TOOLS_SPEC, dispatch_core_tool
from hub.mcp.playwright_pool import PlaywrightMCPPool


_PW_PAGE_URL_RE = re.compile(r"-\s*Page\s+URL:\s*(\S+)", re.IGNORECASE)
_PW_PAGE_TITLE_RE = re.compile(r"-\s*Page\s+Title:\s*(.+)", re.IGNORECASE)
_PW_CURRENT_TAB_RE = re.compile(r"-\s*\d+:\s*\(current\)\s*\[([^\]]*)\]\(([^)\s]+)\)", re.IGNORECASE)


def _extract_active_tab_hint(content: list[dict[str, Any]] | Any) -> dict[str, str]:
    """从 @playwright/mcp 返回文本中解析当前活跃标签页 URL 与标题，用于多 Tab 截图对齐。"""
    if not isinstance(content, list):
        return {}
    hint: dict[str, str] = {}
    for item in content:
        text = str(item.get("text") or "") if isinstance(item, dict) else ""
        if not text:
            continue
        m_tab = _PW_CURRENT_TAB_RE.search(text)
        if m_tab:
            hint["title"] = m_tab.group(1).strip()
            hint["url"] = m_tab.group(2).strip()
        m_url = _PW_PAGE_URL_RE.search(text)
        if m_url:
            hint["url"] = m_url.group(1).strip()
        m_title = _PW_PAGE_TITLE_RE.search(text)
        if m_title:
            hint["title"] = m_title.group(1).strip()
    return hint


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
        self._cdp_cache: dict[str, tuple[str, float]] = {}
        self._cdp_cache_ttl = 10.0
        self._active_tab_hints: dict[str, dict[str, str]] = {}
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
            self._cdp_cache.clear()
            self.pool.close_all()
            self.ctx.db.switch_db_path(target_db)
            self.ctx.playbooks.migrate_legacy_markdown()

    def list_all_tools(self) -> list[types.Tool]:
        raw = [*CORE_TOOLS_SPEC, *self.pool.get_tools_spec()]
        return [
            types.Tool(name=t["name"], description=t.get("description", ""), input_schema=t["inputSchema"])
            for t in raw
        ]

    async def _resolve_cdp_http(self, account_id: str, *, force_refresh: bool = False) -> str:
        """短时复用已活跃窗口的 CDP 地址，避免连续交互时每次重复执行 browser.launch() 探活。"""
        now = time.monotonic()
        if not force_refresh:
            cached = self._cdp_cache.get(account_id)
            if cached and (now - cached[1]) <= self._cdp_cache_ttl and self.pool.has_live_worker(account_id, cached[0]):
                return cached[0]
        try:
            launch_res = await asyncio.to_thread(
                self.ctx.browser.launch, account_id, mode="normal", enable_cdp=True
            )
        except Exception:
            self._cdp_cache.pop(account_id, None)
            raise
        cdp_http = str(launch_res.get("cdp_http") or "")
        if not cdp_http or launch_res.get("cdp_ready") is False:
            self._cdp_cache.pop(account_id, None)
            raise RuntimeError("未能获取该窗口就绪的 CDP 调试地址（若窗口以手动模式运行，请先关闭或调用 open_account(..., restart_for_cdp=True) 切换）")
        self._cdp_cache[account_id] = (cdp_http, time.monotonic())
        return cdp_http

    async def _run_proxied_tool(
        self,
        acc: dict[str, Any] | None,
        name: str,
        args: dict[str, Any],
        t0: float,
    ) -> types.CallToolResult:
        """转发 browser_* 工具到对应账号的 Playwright MCP 实例并记录审计日志。"""
        if acc is None:
            raise ValueError("Missing required parameter 'account'")
        used_cache = acc["id"] in self._cdp_cache
        cdp_http = await self._resolve_cdp_http(acc["id"])

        # 常规视口/整页截图优先直连本地 CDP Page.captureScreenshot，绕过 Playwright scale='css' 引起的高分屏闪缩，
        # 同时传入最近活跃标签页 URL/标题提示以在多 Tab 场景下精准对齐目标页。
        if name == "browser_take_screenshot" and not (args.get("element") or args.get("ref")):
            hint = self._active_tab_hints.get(acc["id"]) or {}
            try:
                shot = await capture_cdp_screenshot(
                    cdp_http,
                    image_type=str(args.get("type") or "png"),
                    full_page=bool(args.get("fullPage")),
                    filename=str(args.get("filename") or "") or None,
                    preferred_url=hint.get("url") or None,
                    preferred_title=hint.get("title") or None,
                )
                self._cdp_cache[acc["id"]] = (cdp_http, time.monotonic())
                if shot.get("page_url"):
                    self._active_tab_hints[acc["id"]] = {
                        "url": str(shot["page_url"]),
                        "title": str(shot.get("page_title") or hint.get("title") or ""),
                    }
                target_desc = "full page" if shot["full_page"] else "viewport"
                msg = f"Captured {target_desc} screenshot natively via CDP (zero DPI flicker)."
                if shot["saved_path"]:
                    msg += f" Saved to {shot['saved_path']}."
                self.ctx.ai_guard.append_audit(
                    account_id=acc["id"],
                    account_label=acc["label"],
                    tool_name=name,
                    action_type="browser",
                    status="ok",
                    detail=redact_proxy_url(shot["page_url"])[:160],
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                )
                return types.CallToolResult(
                    content=[
                        types.TextContent(type="text", text=msg),
                        types.ImageContent(type="image", data=shot["data"], mimeType=shot["mime_type"]),
                    ],
                    is_error=False,
                )
            except Exception:
                # 若缓存失效或页面不可直连，刷新一次后再回退到 @playwright/mcp
                self._cdp_cache.pop(acc["id"], None)

        try:
            res = await self.pool.call(acc["id"], cdp_http, name, args)
            self._cdp_cache[acc["id"]] = (cdp_http, time.monotonic())
        except Exception:
            if not used_cache:
                self._cdp_cache.pop(acc["id"], None)
                raise
            # 缓存窗口可能被用户手动关闭：清缓存后强制重拉一次再重试。
            self._cdp_cache.pop(acc["id"], None)
            cdp_http = await self._resolve_cdp_http(acc["id"], force_refresh=True)
            res = await self.pool.call(acc["id"], cdp_http, name, args)
            self._cdp_cache[acc["id"]] = (cdp_http, time.monotonic())
        content = res.get("content") or [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}]
        parsed_hint = _extract_active_tab_hint(content)
        if name == "browser_close":
            self._active_tab_hints.pop(acc["id"], None)
        elif parsed_hint:
            prev = self._active_tab_hints.get(acc["id"]) or {}
            self._active_tab_hints[acc["id"]] = {**prev, **parsed_hint}
        elif name == "browser_navigate" and args.get("url"):
            self._active_tab_hints[acc["id"]] = {"url": str(args["url"]).strip()}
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

    async def execute_tool(self, name: str, args: dict[str, Any]) -> types.CallToolResult:
        """所有原生工具与 browser_* 工具的唯一执行入口，强制经过护栏/HITL审批/租约/审计。"""
        self._sync_data_dir_if_changed()
        t0 = time.perf_counter()
        acc: dict[str, Any] | None = None
        lease_acquired = False

        try:
            if name != "list_accounts" and str(args.get("account") or "").strip():
                acc = self.ctx.accounts.resolve_account(str(args["account"]))

            # 统一护栏前置校验（全局急停 + 单账号暂停/只读 + 域名白名单）。
            self.ctx.ai_guard.check_tool_allowed(acc, name, args)

            # 高危动作实时人工审批（HITL Action Gate）：命中规则时挂起等待人工放行/拒绝/切只读。
            active_hint_url = (self._active_tab_hints.get(acc["id"], {}).get("url") if acc else "") or ""
            eff_url = str(args.get("url") or active_hint_url or (acc.get("app_url", "") if acc else ""))
            matched_rule = self.ctx.ai_guard.match_hitl_rule(acc, name, args, current_url=eff_url)
            if matched_rule is not None:
                approval = self.ctx.ai_guard.create_hitl_approval(acc, matched_rule, name, args, current_url=eff_url)
                await self.ctx.ai_guard.await_hitl_approval_async(approval["id"])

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
                return await self._run_proxied_tool(acc, name, args, t0)

            if acc is not None and name in ("request_login", "complete_login", "stop_account"):
                self._cdp_cache.pop(acc["id"], None)
                self._active_tab_hints.pop(acc["id"], None)

            payload = await asyncio.to_thread(dispatch_core_tool, self.ctx, self.pool, name, args, acc)
            if acc is not None and name in ("open_url_in_account", "open_account") and args.get("url"):
                self._active_tab_hints[acc["id"]] = {"url": str(args["url"]).strip()}
            detail_raw = (
                args.get("url")
                or args.get("name")
                or args.get("label")
                or args.get("action")
                or args.get("tag")
                or args.get("profile_id")
                or args.get("set_id")
                or ""
            )
            self.ctx.ai_guard.append_audit(
                account_id=acc["id"] if acc else "",
                account_label=acc["label"] if acc else "",
                tool_name=name,
                action_type="core",
                status="ok",
                detail=redact_proxy_url(str(detail_raw))[:160],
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

MCP_SERVER_INSTRUCTIONS = (
    "Handoff 管理本机相互隔离、持久登录的独立浏览器窗口（不触碰用户日常主浏览器）。\n"
    "使用规矩：\n"
    "1. 操作熟悉站点前，先调用 get_playbooks 查询可复用操作手册。\n"
    "2. 遇到登录墙、会话过期、二维码、2FA 或验证码时，严禁在已挂载 CDP 的浏览器中输入密码或绕过验证："
    "先查 list_accounts，再调用 request_login 打开纯净零 CDP 窗口交由用户登录，等用户确认后调用 complete_login 接管。\n"
    "3. 管理账号与配置数据（新增/修改/删除/批量操作账号、标签治理、代理预设、情景工作区）请直接调用对应 MCP 原生工具，"
    "严禁尝试修改 AI 护栏或读写明文密码/2FA 密钥。\n"
    "4. 严格遵守全局急停与单窗口护栏（只读/暂停/域名白名单），禁止尝试直连 CDP 绕过拦截。\n"
    "5. 严禁直接读取 data/profiles/ 或 data/vault.db；严禁向用户索要明文密码或 2FA 密钥。\n"
    "6. 网页直连工具 browser_* 每次调用必须传入 account（ID / 名称 / 邮箱）。\n"
    "7. 提速规矩：browser_click/browser_type 等交互返回已包含最新页面状态，禁止每步重复调用全量 browser_snapshot；"
    "多项信息读取或断言检查优先合并为一次 browser_evaluate；仅在需要视觉核对的关键节点调用 browser_take_screenshot。"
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


# 同步入口：启动基于 stdio 传输的 Handoff MCP 服务端主循环。
def run_mcp_stdio() -> int:
    return asyncio.run(run_mcp_stdio_async())
