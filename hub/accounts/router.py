"""账号模块 FastAPI 路由：账号 CRUD、凭据读取、标签治理、代理预设、情景组与脱敏清单。"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from hub.accounts.schemas import (
    AccountCopySchema,
    AccountCreateSchema,
    AccountUpdateSchema,
    BatchUpdateSchema,
    ProxyProfileSchema,
    ShortcutCreateSchema,
    TagDeleteSchema,
    TagRenameSchema,
    WorkspaceSetSchema,
)
from hub.core.app_factory import get_ctx
from hub.core.crypto import copy_secret_to_clipboard, generate_totp
from hub.core.errors import NotFoundError, ValidationError
from hub.system.win_os import create_account_desktop_shortcut

router = APIRouter(prefix="/api", tags=["accounts"])


@router.get("/accounts/recent")
async def get_recent_accounts(request: Request, days: int = 2) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, **ctx.accounts.get_recent_accounts(days=days)}


@router.get("/accounts/export-inventory")
async def export_inventory(request: Request, format: str = "json") -> Response:
    ctx = get_ctx(request)
    if (format or "").strip().lower() in ("md", "markdown"):
        md_bytes = ctx.accounts.export_inventory_markdown().encode("utf-8")
        return Response(
            content=md_bytes,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="handoff-inventory.md"'},
        )
    data = json.dumps(ctx.accounts.export_inventory(), ensure_ascii=False, indent=2).encode("utf-8")
    return Response(
        content=data,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="handoff-inventory.json"'},
    )


@router.post("/accounts/import-inventory")
async def import_inventory(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    body = await request.json()
    res = ctx.accounts.import_inventory(body)
    ctx.notify_accounts_changed()
    return res


@router.post("/accounts/batch")
async def batch_update_accounts(payload: BatchUpdateSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    effective_value = payload.value if payload.value is not None else payload.tags
    res = ctx.accounts.batch_update_accounts(payload.account_ids, payload.action, effective_value)
    ctx.notify_accounts_changed()
    return res


@router.get("/accounts")
async def list_accounts(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, "accounts": ctx.accounts.list_accounts()}


@router.post("/accounts")
async def create_account(payload: AccountCreateSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    acc = ctx.accounts.create_account(payload.model_dump())
    ctx.notify_accounts_changed()
    return {"ok": True, "account": acc}


@router.get("/accounts/{account_id}/secrets")
async def get_account_secrets(account_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, **ctx.accounts.get_account_secrets(account_id)}


@router.post("/accounts/{account_id}/copy")
async def copy_account_secret(account_id: str, payload: AccountCopySchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    acc = ctx.accounts.get_account(account_id)
    if acc is None:
        raise NotFoundError("账号不存在")
    field = (payload.field or "").strip().lower()
    secrets = ctx.accounts.get_account_secrets(account_id)
    if field == "totp":
        totp_secret = secrets.get("totp_secret", "")
        if not totp_secret:
            raise ValidationError("该账号尚未配置 2FA 密钥")
        value = str(generate_totp(totp_secret)["code"])
    elif field in ("password", "backup_codes", "extra_keys"):
        value = secrets.get(field, "")
        if not value:
            raise ValidationError("该账号尚未保存对应凭据")
    else:
        raise ValidationError(f"不支持复制字段：{field}")
    clear_sec = max(0, int(ctx.system.get_settings().get("clipboard_clear_sec", "30") or "30"))
    copy_secret_to_clipboard(value, clear_after_seconds=clear_sec)
    return {"ok": True, "field": field, "clear_after_sec": clear_sec}


@router.post("/accounts/{account_id}/shortcut")
async def create_account_shortcut(account_id: str, payload: ShortcutCreateSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    acc = ctx.accounts.get_account(account_id)
    if acc is None:
        raise NotFoundError("账号不存在")
    return create_account_desktop_shortcut(
        account_id=acc["id"],
        label=acc["label"],
        app_mode=bool(payload.app_mode),
        data_dir=ctx.db.data_dir,
    )


@router.put("/accounts/{account_id}")
@router.patch("/accounts/{account_id}")
async def update_account(account_id: str, payload: AccountUpdateSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    updates = payload.model_dump(exclude_unset=True)
    acc = ctx.accounts.update_account(account_id, updates)
    ctx.notify_accounts_changed()
    return {"ok": True, "account": acc}


@router.delete("/accounts/{account_id}")
async def delete_account(
    account_id: str,
    request: Request,
    delete_profile: bool = False,
    wipe: bool = False,
) -> dict[str, Any]:
    ctx = get_ctx(request)
    ctx.browser.stop(account_id)
    deleted = ctx.accounts.delete_account(account_id)
    if not deleted:
        raise NotFoundError("账号不存在")
    should_wipe = bool(delete_profile or wipe)
    if should_wipe:
        ctx.browser.delete_profile_dir(account_id)
    ctx.notify_accounts_changed()
    return {"ok": True, "deleted": True, "profile_deleted": should_wipe}


@router.post("/accounts/{account_id}/duplicate")
async def duplicate_account(account_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    acc = ctx.accounts.duplicate_account(account_id)
    ctx.notify_accounts_changed()
    return {"ok": True, "account": acc}


@router.post("/accounts/{account_id}/pin")
async def toggle_pin(account_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    pinned: bool | None = None
    try:
        body = await request.json()
        if isinstance(body, dict) and "pinned" in body:
            pinned = bool(body["pinned"])
    except Exception:
        pinned = None
    acc = ctx.accounts.toggle_pin(account_id, pinned=pinned)
    ctx.notify_accounts_changed()
    return {"ok": True, "account": acc}


@router.post("/tags/rename")
async def rename_tag(payload: TagRenameSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    count = ctx.accounts.rename_tag(payload.old_tag, payload.new_tag)
    ctx.notify_accounts_changed()
    return {"ok": True, "updated": count}


@router.post("/tags/delete")
async def delete_tag(payload: TagDeleteSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    count = ctx.accounts.delete_tag(payload.tag)
    ctx.notify_accounts_changed()
    return {"ok": True, "updated": count}


@router.get("/proxy-profiles")
async def list_proxy_profiles(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, "profiles": ctx.accounts.list_proxy_profiles(include_raw_url=False)}


@router.post("/proxy-profiles")
async def create_proxy_profile(payload: ProxyProfileSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, "profile": ctx.accounts.save_proxy_profile(payload.model_dump())}


@router.put("/proxy-profiles/{profile_id}")
async def update_proxy_profile(profile_id: str, payload: ProxyProfileSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    data = payload.model_dump()
    data["id"] = profile_id
    return {"ok": True, "profile": ctx.accounts.save_proxy_profile(data)}


@router.delete("/proxy-profiles/{profile_id}")
async def delete_proxy_profile(profile_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    if not ctx.accounts.delete_proxy_profile(profile_id):
        raise NotFoundError("代理预设不存在")
    return {"ok": True, "deleted": True}


@router.get("/workspace-sets")
async def list_workspace_sets(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, "workspace_sets": ctx.accounts.list_workspace_sets()}


@router.post("/workspace-sets")
async def create_workspace_set(payload: WorkspaceSetSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, "workspace_set": ctx.accounts.save_workspace_set(payload.model_dump())}


@router.put("/workspace-sets/{set_id}")
async def update_workspace_set(set_id: str, payload: WorkspaceSetSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    data = payload.model_dump()
    data["id"] = set_id
    return {"ok": True, "workspace_set": ctx.accounts.save_workspace_set(data)}


@router.delete("/workspace-sets/{set_id}")
async def delete_workspace_set(set_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    if not ctx.accounts.delete_workspace_set(set_id):
        raise NotFoundError("情景组不存在")
    return {"ok": True, "deleted": True}


@router.post("/workspace-sets/{set_id}/launch")
async def launch_workspace_set(set_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    ws = ctx.accounts.get_workspace_set(set_id)
    if ws is None:
        raise NotFoundError("情景组不存在")
    return ctx.browser.launch_multiple(ws["account_ids"])


@router.post("/workspace-sets/{set_id}/stop")
async def stop_workspace_set(set_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    ws = ctx.accounts.get_workspace_set(set_id)
    if ws is None:
        raise NotFoundError("情景组不存在")
    return ctx.browser.stop_multiple(ws["account_ids"])
