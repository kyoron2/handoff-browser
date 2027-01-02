"""Handoff MCP 原生工具定义与业务分发器。

本模块将原生工具的 JSON Schema 与业务执行逻辑从 ``server.py`` 拆离，
统一保证：
1. 严禁经 MCP 读写密码、TOTP 密钥等保险库凭据，也严禁 AI 修改任何护栏开关；
2. 批量与全局写操作（如批量改账号、重命名/删除标签）逐个受影响账号校验护栏；
3. 代理地址在所有返回值中保持脱敏，情景组支持按账号名称/邮箱自动解析 ID。
"""

from __future__ import annotations

from typing import Any

from hub.accounts.schemas import reject_sensitive_fields
from hub.core.context import AppContext
from hub.core.crypto import generate_totp
from hub.core.errors import NotFoundError, ValidationError
from hub.mcp.playwright_pool import PlaywrightMCPPool

GUARDRAIL_ACCOUNT_FIELDS = frozenset({"ai_readonly", "ai_paused", "ai_allowed_domains"})
BATCH_ALLOWED_ACTIONS = frozenset(
    {"pin", "unpin", "add_tag", "remove_tag", "set_browser", "set_proxy_profile"}
)

_QUICK_URLS_SCHEMA: dict[str, Any] = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"label": {"type": "string"}, "url": {"type": "string"}},
        "required": ["url"],
        "additionalProperties": False,
    },
}

CORE_TOOLS_SPEC: list[dict[str, Any]] = [
    {"name": "list_accounts", "description": "List all isolated Handoff accounts with live running status and playbooks.", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "create_account", "description": "Create a new isolated Handoff browser account (non-sensitive metadata only).", "inputSchema": {"type": "object", "properties": {"label": {"type": "string"}, "email": {"type": "string"}, "app_url": {"type": "string"}, "tier": {"type": "string", "enum": ["hot", "cold"]}, "browser": {"type": "string", "enum": ["edge", "chrome"]}, "proxy_url": {"type": "string"}, "proxy_profile_id": {"type": "string"}, "color": {"type": "string"}, "notes": {"type": "string"}, "pinned": {"type": "boolean"}, "tags": {"type": "array", "items": {"type": "string"}}, "quick_urls": _QUICK_URLS_SCHEMA}, "required": ["label"], "additionalProperties": False}},
    {"name": "update_account", "description": "Safely edit non-sensitive metadata of an account.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "label": {"type": "string"}, "email": {"type": "string"}, "app_url": {"type": "string"}, "tier": {"type": "string", "enum": ["hot", "cold"]}, "browser": {"type": "string", "enum": ["edge", "chrome"]}, "proxy_url": {"type": "string"}, "proxy_profile_id": {"type": "string"}, "color": {"type": "string"}, "notes": {"type": "string"}, "pinned": {"type": "boolean"}, "tags": {"type": "array", "items": {"type": "string"}}, "quick_urls": _QUICK_URLS_SCHEMA}, "required": ["account"], "additionalProperties": False}},
    {"name": "delete_account", "description": "Stop and delete an account from Handoff (keeps local browser profile directory by default).", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "delete_profile": {"type": "boolean", "default": False}}, "required": ["account"], "additionalProperties": False}},
    {"name": "batch_update_accounts", "description": "Batch update non-sensitive properties (pin, tags, browser, proxy_profile) across multiple accounts.", "inputSchema": {"type": "object", "properties": {"accounts": {"type": "array", "items": {"type": "string"}}, "action": {"type": "string", "enum": ["pin", "unpin", "add_tag", "remove_tag", "set_browser", "set_proxy_profile"]}, "value": {}}, "required": ["accounts", "action"], "additionalProperties": False}},
    {"name": "manage_tags", "description": "Rename or delete a tag globally across all Handoff accounts.", "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["rename", "delete"]}, "tag": {"type": "string"}, "new_tag": {"type": "string"}}, "required": ["action", "tag"], "additionalProperties": False}},
    {"name": "list_proxy_profiles", "description": "List all saved Handoff proxy profiles with redacted credentials.", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "save_proxy_profile", "description": "Create or update a reusable proxy profile (omit id to create).", "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "name": {"type": "string"}, "proxy_url": {"type": "string"}, "note": {"type": "string"}}, "required": ["name"], "additionalProperties": False}},
    {"name": "delete_proxy_profile", "description": "Delete a saved proxy profile by profile_id and unbind linked accounts.", "inputSchema": {"type": "object", "properties": {"profile_id": {"type": "string"}}, "required": ["profile_id"], "additionalProperties": False}},
    {"name": "list_workspace_sets", "description": "List all saved workspace sets (account groups).", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "save_workspace_set", "description": "Create or update a workspace set (omit id to create; accounts accept IDs, labels, or emails).", "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "name": {"type": "string"}, "accounts": {"type": "array", "items": {"type": "string"}}, "color": {"type": "string"}}, "required": ["name"], "additionalProperties": False}},
    {"name": "delete_workspace_set", "description": "Delete a workspace set by set_id.", "inputSchema": {"type": "object", "properties": {"set_id": {"type": "string"}}, "required": ["set_id"], "additionalProperties": False}},
    {"name": "open_account", "description": "Launch or reuse an isolated browser window with localhost CDP enabled.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "enable_cdp": {"type": "boolean", "default": True}, "restart_for_cdp": {"type": "boolean", "default": False}, "url": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "stop_account", "description": "Cleanly stop an isolated browser window and its Playwright MCP worker.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "list_tabs", "description": "List open tabs (id, title, url) in a running isolated browser window.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "open_url_in_account", "description": "Open an http(s) URL inside an account's isolated browser window.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "url": {"type": "string"}}, "required": ["account", "url"], "additionalProperties": False}},
    {"name": "get_totp", "description": "Return the ephemeral 6-digit TOTP 2FA code for an account (never exposes secrets).", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "request_login", "description": "Start a guided HITL website login handoff by opening a clean zero-CDP browser window.", "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}, "account": {"type": "string"}, "label": {"type": "string"}, "email": {"type": "string"}, "browser": {"type": "string"}, "proxy_url": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}}, "notes": {"type": "string"}}, "required": ["url"], "additionalProperties": False}},
    {"name": "complete_login", "description": "Finalize a login handoff after the user confirms sign-in, flush cookies, and re-attach CDP.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "url": {"type": "string"}, "attach_cdp": {"type": "boolean", "default": True}, "label": {"type": "string"}, "email": {"type": "string"}, "notes": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}}}, "required": ["account"], "additionalProperties": False}},
    {"name": "get_playbooks", "description": "List or read reusable web playbooks for an account.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "name": {"type": "string"}}, "required": ["account"], "additionalProperties": False}},
    {"name": "save_playbook", "description": "Save a draft web playbook into Handoff's database.", "inputSchema": {"type": "object", "properties": {"account": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"}, "content": {"type": "string"}, "site": {"type": "string"}, "scope": {"type": "string", "default": "account"}}, "required": ["account", "name", "description", "content"], "additionalProperties": False}},
]


def _reject_forbidden_mcp_fields(payload: dict[str, Any]) -> None:
    """拦截保险库敏感凭据字段与 AI 护栏开关字段，防止 AI 越权读写。"""
    reject_sensitive_fields(payload)
    forbidden = sorted(k for k in payload.keys() if k in GUARDRAIL_ACCOUNT_FIELDS)
    if forbidden:
        raise ValueError("AI 护栏设置仅允许在桌面端或终端 handoff guard 手动修改：" + ", ".join(forbidden))


def _handle_list_accounts(ctx: AppContext) -> dict[str, Any]:
    """返回全部账号状态、代理预设绑定、运行状态与可用手册。"""
    running = set(ctx.browser.running_ids())
    ports = ctx.browser.running_cdp_ports()
    items = []
    for a in ctx.accounts.list_accounts():
        pbs = ctx.playbooks.list_for_account(a["id"], account_url=a["app_url"])
        items.append(
            {
                "id": a["id"], "label": a["label"], "email": a["email"], "app_url": a["app_url"],
                "tags": a["tags"], "notes": a["notes"], "pinned": a["pinned"], "browser": a["browser"],
                "proxy_profile_id": a["proxy_profile_id"], "running": a["id"] in running,
                "cdp_port": ports.get(a["id"]), "ai_readonly": a["ai_readonly"],
                "ai_paused": a["ai_paused"], "playbooks": [p["name"] for p in pbs],
            }
        )
    return {"accounts": items, "count": len(items), "global_ai_paused": ctx.ai_guard.is_global_paused()}


def _handle_account_data_tool(
    ctx: AppContext,
    pool: PlaywrightMCPPool,
    name: str,
    args: dict[str, Any],
    acc: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """处理账号增删改、批量操作与全局标签治理类 MCP 工具。"""
    if name == "create_account":
        _reject_forbidden_mcp_fields(args)
        created = ctx.accounts.create_account(args)
        ctx.notify_accounts_changed()
        return {"ok": True, "account": created}

    if name == "update_account":
        assert acc is not None
        _reject_forbidden_mcp_fields(args)
        updates = {k: v for k, v in args.items() if k != "account"}
        updated = ctx.accounts.update_account(acc["id"], updates)
        ctx.notify_accounts_changed()
        return {"account": updated}

    if name == "delete_account":
        assert acc is not None
        pool.evict_account(acc["id"])
        ctx.browser.stop(acc["id"])
        deleted = ctx.accounts.delete_account(acc["id"])
        if not deleted:
            raise NotFoundError("账号不存在")
        delete_profile = bool(args.get("delete_profile", False))
        if delete_profile:
            ctx.browser.delete_profile_dir(acc["id"])
        ctx.notify_accounts_changed()
        return {"ok": True, "deleted": True, "account_id": acc["id"], "profile_deleted": delete_profile}

    if name == "batch_update_accounts":
        action = str(args.get("action") or "").strip()
        if action not in BATCH_ALLOWED_ACTIONS:
            raise ValidationError(f"MCP 批量操作仅支持 {', '.join(sorted(BATCH_ALLOWED_ACTIONS))}（拒绝 {action}）")
        raw_targets = args.get("accounts") or []
        if not isinstance(raw_targets, list) or not raw_targets:
            raise ValidationError("accounts 不能为空")
        resolved_ids: list[str] = []
        for query in raw_targets:
            target = ctx.accounts.resolve_account(str(query))
            ctx.ai_guard.check_tool_allowed(target, name, args)
            if target["id"] not in resolved_ids:
                resolved_ids.append(target["id"])
        res = ctx.accounts.batch_update_accounts(resolved_ids, action, args.get("value"))
        ctx.notify_accounts_changed()
        return {**res, "account_ids": resolved_ids}

    if name == "manage_tags":
        action = str(args.get("action") or "").strip()
        tag = str(args.get("tag") or "").strip()
        if not tag:
            raise ValidationError("tag 不能为空")
        # 逐个校验包含该标签的账号，避免绕过单账号只读/暂停护栏。
        for item in ctx.accounts.list_accounts():
            if tag in item["tags"]:
                ctx.ai_guard.check_tool_allowed(item, name, args)
        if action == "rename":
            new_tag = str(args.get("new_tag") or "").strip()
            count = ctx.accounts.rename_tag(tag, new_tag)
            ctx.notify_accounts_changed()
            return {"ok": True, "action": "rename", "old_tag": tag, "new_tag": new_tag, "updated": count}
        if action == "delete":
            count = ctx.accounts.delete_tag(tag)
            ctx.notify_accounts_changed()
            return {"ok": True, "action": "delete", "tag": tag, "updated": count}
        raise ValidationError(f"不支持的标签操作：{action}")

    return None


def _handle_collection_tool(ctx: AppContext, name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """处理代理预设与情景工作区的查询、保存与删除工具。"""
    if name == "list_proxy_profiles":
        return {"profiles": ctx.accounts.list_proxy_profiles(include_raw_url=False)}

    if name == "save_proxy_profile":
        prof_id = str(args.get("id") or "").strip()
        if prof_id:
            # 防止通过修改代理预设间接绕过已暂停/只读账号的网络护栏。
            for item in ctx.accounts.list_accounts():
                if item.get("proxy_profile_id") == prof_id:
                    ctx.ai_guard.check_tool_allowed(item, name, args)
        payload = {
            "id": prof_id,
            "name": str(args.get("name") or "").strip(),
            "proxy_url": str(args.get("proxy_url") or "").strip(),
            "note": str(args.get("note") or "").strip(),
        }
        return {"ok": True, "profile": ctx.accounts.save_proxy_profile(payload)}

    if name == "delete_proxy_profile":
        profile_id = str(args.get("profile_id") or "").strip()
        for item in ctx.accounts.list_accounts():
            if item.get("proxy_profile_id") == profile_id:
                ctx.ai_guard.check_tool_allowed(item, name, args)
        if not ctx.accounts.delete_proxy_profile(profile_id):
            raise NotFoundError("代理预设不存在")
        ctx.notify_accounts_changed()
        return {"ok": True, "deleted": True, "profile_id": profile_id}

    if name == "list_workspace_sets":
        return {"workspace_sets": ctx.accounts.list_workspace_sets()}

    if name == "save_workspace_set":
        resolved_ids: list[str] = []
        for query in args.get("accounts") or []:
            acc = ctx.accounts.resolve_account(str(query))
            if acc["id"] not in resolved_ids:
                resolved_ids.append(acc["id"])
        payload = {
            "id": str(args.get("id") or "").strip(),
            "name": str(args.get("name") or "").strip(),
            "account_ids": resolved_ids,
            "color": str(args.get("color") or "").strip(),
        }
        return {"ok": True, "workspace_set": ctx.accounts.save_workspace_set(payload)}

    if name == "delete_workspace_set":
        set_id = str(args.get("set_id") or "").strip()
        if not ctx.accounts.delete_workspace_set(set_id):
            raise NotFoundError("情景组不存在")
        return {"ok": True, "deleted": True, "set_id": set_id}

    return None


def _handle_login_handoff_tool(
    ctx: AppContext,
    pool: PlaywrightMCPPool,
    name: str,
    args: dict[str, Any],
    acc: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """处理人工引导登录（request_login / complete_login）流程。"""
    if name == "request_login":
        target_url = str(args["url"]).strip()
        if acc is None:
            fallback_label = target_url.split("/")[2] if "://" in target_url else "新窗口"
            acc = ctx.accounts.create_account(
                {
                    "label": str(args.get("label") or fallback_label),
                    "email": str(args.get("email") or ""),
                    "browser": str(args.get("browser") or "edge"),
                    "proxy_url": str(args.get("proxy_url") or ""),
                    "app_url": target_url,
                    "tags": args.get("tags") or [],
                    "notes": str(args.get("notes") or ""),
                }
            )
            ctx.notify_accounts_changed()
        pool.evict_account(acc["id"])
        ctx.browser.stop(acc["id"])
        login_res = ctx.browser.start_official_login(
            profile_id=acc["id"],
            browser=acc["browser"],
            proxy_url=ctx.accounts.resolve_proxy_for_account(acc["id"]),
            start_url=target_url,
        )
        return {
            "ok": True,
            "account_id": acc["id"],
            "label": acc["label"],
            "login_window": login_res,
            "message": "已打开纯净登录窗口，请让用户完成登录后调用 complete_login",
        }

    if name == "complete_login":
        assert acc is not None
        ctx.browser.stop(acc["id"])
        detected = ctx.browser.poll_official_login(acc["id"])
        updates: dict[str, Any] = {}
        for field in ("label", "notes", "tags"):
            if field in args and args[field] is not None:
                updates[field] = args[field]
        if args.get("email") or detected.get("email"):
            updates["email"] = str(args.get("email") or detected.get("email") or "")
        if updates:
            acc = ctx.accounts.update_account(acc["id"], updates)
            ctx.notify_accounts_changed()
        cdp_res = {}
        if args.get("attach_cdp", True):
            cdp_res = ctx.browser.launch(acc["id"], target_url=args.get("url"), enable_cdp=True)
        return {"ok": True, "account": acc, "detected_email": detected.get("email", ""), "cdp": cdp_res}

    return None


# 统一路由所有 Handoff 原生 MCP 工具到对应业务处理器，确保每个工具返回结构化结果。
def dispatch_core_tool(
    ctx: AppContext,
    pool: PlaywrightMCPPool,
    name: str,
    args: dict[str, Any],
    acc: dict[str, Any] | None,
) -> Any:
    """统一分发所有 Handoff 原生 MCP 工具。"""
    if name == "list_accounts":
        return _handle_list_accounts(ctx)

    for handler in (
        lambda: _handle_account_data_tool(ctx, pool, name, args, acc),
        lambda: _handle_collection_tool(ctx, name, args),
        lambda: _handle_login_handoff_tool(ctx, pool, name, args, acc),
    ):
        result = handler()
        if result is not None:
            return result

    if name == "open_account":
        assert acc is not None
        res = ctx.browser.launch(
            acc["id"],
            target_url=args.get("url"),
            enable_cdp=bool(args.get("enable_cdp", True)),
            restart_if_no_cdp=bool(args.get("restart_for_cdp", False)),
        )
        pbs = ctx.playbooks.list_for_account(acc["id"], account_url=acc["app_url"])
        return {**res, "available_playbooks": [{"name": p["name"], "description": p["description"], "status": p["status"]} for p in pbs]}

    if name == "stop_account":
        assert acc is not None
        pool.evict_account(acc["id"])
        return ctx.browser.stop(acc["id"])

    if name == "list_tabs":
        assert acc is not None
        return {"tabs": ctx.browser.list_tabs(acc["id"])}

    if name == "open_url_in_account":
        assert acc is not None
        return ctx.browser.open_url(acc["id"], str(args["url"]))

    if name == "get_totp":
        assert acc is not None
        secret = ctx.accounts.get_account_secrets(acc["id"]).get("totp_secret", "")
        if not secret:
            raise ValueError(f"账号「{acc['label']}」尚未配置 TOTP 密钥")
        return {"account_id": acc["id"], **generate_totp(secret)}

    if name == "get_playbooks":
        assert acc is not None
        q = args.get("name")
        if q:
            pb = ctx.playbooks.find_for_account(acc["id"], str(q), account_url=acc["app_url"])
            if pb is None:
                raise ValueError(f"未找到 Playbook：{q}")
            return {"playbook": pb}
        return {"playbooks": ctx.playbooks.list_for_account(acc["id"], account_url=acc["app_url"])}

    if name == "save_playbook":
        assert acc is not None
        pb = ctx.playbooks.save(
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
