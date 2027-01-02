"""系统模块 FastAPI 路由：健康检查、全局状态、设置、数据目录、备份同步、路由注册、更新与 MCP 安装。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from hub import __version__
from hub.browser.driver import detect_browsers
from hub.browser.proxy import check_local_proxy_online
from hub.core.app_factory import get_ctx
from hub.core.crypto import copy_secret_to_clipboard, generate_totp
from hub.mcp.playwright_pool import get_playwright_runtime_status
from hub.system.schemas import (
    AutostartSchema,
    ClipboardSchema,
    DataDirImportLegacySchema,
    DataDirUpdateSchema,
    McpInstallSchema,
    SyncActionSchema,
    SyncConfigSchema,
    VaultExportSchema,
    VaultImportSchema,
)
from hub.system.updater import check_for_updates
from hub.system.win_os import (
    is_autostart_enabled,
    is_router_registered,
    launch_test_picker,
    open_folder_in_explorer,
    open_windows_default_apps,
    pick_folder_fallback,
    register_as_browser,
    set_autostart,
    unregister_as_browser,
)

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health_check(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {
        "ok": True,
        "app": "handoff",
        "version": __version__,
        "data_dir": str(ctx.db.data_dir),
    }


@router.get("/state")
async def get_app_state(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    settings = ctx.system.get_settings()
    running = set(ctx.browser.running_ids())
    cdp_ports = ctx.browser.running_cdp_ports()
    leases = ctx.ai_guard.get_active_leases()
    dpapi_mismatch = False
    accounts = []
    for acc in ctx.accounts.list_accounts():
        aid = acc["id"]
        size_mb = ctx.browser.profile_size_mb(aid)
        pbs = ctx.playbooks.list_for_account(aid, account_url=acc.get("app_url", ""))
        totp_data: dict[str, Any] | None = None
        if acc.get("has_totp"):
            try:
                sec = ctx.accounts.get_account_secrets(aid).get("totp_secret", "")
                if sec:
                    totp_data = generate_totp(sec)
                else:
                    dpapi_mismatch = True
            except Exception:
                dpapi_mismatch = True
        is_running = aid in running or aid in cdp_ports
        cdp_port = cdp_ports.get(aid)
        window_mode = "cdp" if cdp_port else ("manual" if is_running else "stopped")
        domains_list = [d.strip() for d in str(acc.get("ai_allowed_domains") or "").split(",") if d.strip()]
        accounts.append(
            {
                **acc,
                "running": is_running,
                "window_mode": window_mode,
                "cdp_port": cdp_port,
                "cdp_http": f"http://127.0.0.1:{cdp_port}" if cdp_port else "",
                "size_mb": size_mb,
                "profile_size_mb": size_mb,
                "playbooks_count": len(pbs),
                "totp": totp_data,
                "ai_allowed_domains_list": domains_list,
                "ai_lease": leases.get(aid),
            }
        )
    proxy_online = check_local_proxy_online(settings.get("flclash_host", ""), settings.get("flclash_port", ""))
    autostart_on = is_autostart_enabled()
    sync_status = ctx.backup.get_sync_status()
    data_dir_info = ctx.system.get_data_dir_info()
    pw_rt = get_playwright_runtime_status()
    mcp_runtime = {
        "mode": "ready" if pw_rt.get("available") else "no_node",
        "ready": bool(pw_rt.get("available")),
        "node": pw_rt.get("node"),
    }
    hitl_pending = ctx.ai_guard.count_pending_hitl_approvals() if hasattr(ctx.ai_guard, "count_pending_hitl_approvals") else 0
    return {
        "ok": True,
        "version": __version__,
        "accounts": accounts,
        "running_count": sum(1 for a in accounts if a["running"]),
        "settings": {k: v for k, v in settings.items() if k != "sync_passphrase_enc"},
        "proxy_profiles": ctx.accounts.list_proxy_profiles(include_raw_url=False),
        "workspace_sets": ctx.accounts.list_workspace_sets(),
        "browsers": detect_browsers(),
        "flclash_online": proxy_online,
        "global_ai_paused": ctx.ai_guard.is_global_paused(),
        "router_registered": is_router_registered(),
        "autostart": autostart_on,
        "autostart_enabled": autostart_on,
        "sync": sync_status,
        "sync_configured": bool(sync_status.get("configured")),
        "sync_has_passphrase": bool(sync_status.get("has_passphrase")),
        "sync_last_at": float(sync_status.get("last_at") or 0),
        "data_dir": data_dir_info["current"],
        "data_dir_default": data_dir_info["default"],
        "data_dir_custom": bool(data_dir_info["is_custom"]),
        "legacy_candidates": data_dir_info["legacy_candidates"],
        "data_dir_info": data_dir_info,
        "dpapi_mismatch": dpapi_mismatch,
        "mcp_runtime": mcp_runtime,
        "hitl_pending_count": hitl_pending,
        "update": ctx.updater.get_status(),
    }


@router.get("/doctor")
async def get_doctor(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return ctx.system.collect_doctor_report(port=request.url.port or 18420)


@router.get("/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    s = ctx.system.get_settings()
    return {"ok": True, "settings": {k: v for k, v in s.items() if k != "sync_passphrase_enc"}}


@router.post("/settings")
@router.put("/settings")
async def update_settings(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    body = await request.json()
    s = ctx.system.update_settings(body, allow_internal=False)
    return {"ok": True, "settings": {k: v for k, v in s.items() if k != "sync_passphrase_enc"}}


@router.get("/data-dir")
async def get_data_dir(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, **ctx.system.get_data_dir_info()}


@router.post("/data-dir")
async def set_data_dir(payload: DataDirUpdateSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return ctx.system.change_data_dir(payload.data_dir, migrate=payload.migrate)


@router.post("/data-dir/import-legacy")
async def import_legacy_data_dir(payload: DataDirImportLegacySchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    res = ctx.system.import_legacy_dir(payload.source_dir)
    ctx.playbooks.migrate_legacy_markdown()
    ctx.notify_accounts_changed()
    return res


@router.post("/data-dir/open")
async def open_data_dir(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    open_folder_in_explorer(ctx.db.data_dir)
    return {"ok": True, "path": str(ctx.db.data_dir)}


@router.post("/dialog/folder")
async def pick_folder(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    initial = ""
    try:
        body = await request.json()
        if isinstance(body, dict):
            initial = str(body.get("initial_dir") or "")
    except Exception:
        initial = ""
    selected = ctx.on_pick_folder(initial) if ctx.on_pick_folder else pick_folder_fallback(initial)
    return {"ok": True, "path": selected}


@router.post("/clipboard")
async def copy_clipboard(payload: ClipboardSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    sec = payload.clear_after_seconds
    if sec is None:
        sec = int(ctx.system.get_settings().get("clipboard_clear_sec", "30") or "30") if payload.secret else 0
    copy_secret_to_clipboard(payload.text, clear_after_seconds=max(0, sec))
    return {"ok": True}


@router.post("/window/show")
async def show_window(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    if ctx.on_show_window is not None:
        ctx.on_show_window()
    return {"ok": True}


@router.post("/autostart")
async def toggle_autostart(payload: AutostartSchema) -> dict[str, Any]:
    return set_autostart(payload.enabled)


@router.post("/router/register")
async def router_register(request: Request) -> dict[str, Any]:
    open_settings = False
    try:
        body = await request.json()
        if isinstance(body, dict) and "open_settings" in body:
            open_settings = bool(body["open_settings"])
    except Exception:
        open_settings = False
    return register_as_browser(open_settings=open_settings)


@router.post("/router/unregister")
async def router_unregister() -> dict[str, Any]:
    return unregister_as_browser()


@router.post("/router/open-settings")
async def router_open_settings() -> dict[str, Any]:
    open_windows_default_apps()
    return {"ok": True}


@router.post("/router/test")
async def router_test() -> dict[str, Any]:
    return launch_test_picker()


@router.post("/vault/export")
async def export_vault(payload: VaultExportSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, "bundle": ctx.backup.export_portable(payload.passphrase)}


@router.post("/vault/import")
async def import_vault(payload: VaultImportSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    res = ctx.backup.import_portable(payload.bundle, payload.passphrase, mode=payload.mode)
    ctx.notify_accounts_changed()
    return res


@router.post("/sync/config")
async def configure_sync(payload: SyncConfigSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    sync_info = ctx.backup.configure_sync(
        folder=payload.resolved_folder(),
        passphrase=payload.passphrase,
        auto=payload.resolved_auto(),
    )
    return {"ok": True, "sync": sync_info}


@router.post("/sync/push")
async def sync_push(payload: SyncActionSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return ctx.backup.sync_push(folder=payload.resolved_folder(), passphrase=payload.passphrase)


@router.post("/sync/pull")
async def sync_pull(payload: SyncActionSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    res = ctx.backup.sync_pull(folder=payload.resolved_folder(), passphrase=payload.passphrase)
    ctx.notify_accounts_changed()
    return res


@router.get("/update/check")
async def update_check(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    s = ctx.system.get_settings()
    proxy_url = f"http://{s['flclash_host']}:{s['flclash_port']}" if s.get("flclash_host") and s.get("flclash_port") else ""
    return check_for_updates(proxy_url=proxy_url)


@router.get("/update/status")
async def update_status(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, **ctx.updater.get_status()}


@router.post("/update/apply")
async def update_apply(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    body = await request.json()
    asset: dict[str, Any] = {}
    if isinstance(body, dict):
        if isinstance(body.get("asset"), dict) and body["asset"]:
            asset = dict(body["asset"])
        else:
            asset = {
                "browser_download_url": str(body.get("asset_url") or body.get("browser_download_url") or ""),
                "name": str(body.get("asset_name") or body.get("name") or "handoff-update.zip"),
                "install_kind": str(body.get("install_kind") or ""),
            }
    s = ctx.system.get_settings()
    proxy_url = f"http://{s['flclash_host']}:{s['flclash_port']}" if s.get("flclash_host") and s.get("flclash_port") else ""
    return {"ok": True, **ctx.updater.start_apply(asset, proxy_url=proxy_url)}


@router.get("/mcp/unified")
async def get_mcp_unified() -> dict[str, Any]:
    from hub.mcp.core_tools import CORE_TOOLS_SPEC
    from hub.mcp.installer import build_unified_mcp_snippets

    return build_unified_mcp_snippets(tools=CORE_TOOLS_SPEC)


@router.post("/mcp/install")
async def install_mcp(payload: McpInstallSchema) -> dict[str, Any]:
    from hub.mcp.installer import install_mcp_config_for_client

    return install_mcp_config_for_client(payload.client)
