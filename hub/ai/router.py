"""AI 模块 FastAPI 路由：全局急停、单窗口护栏、租约、审计流导出与 Playbooks 手册。"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from hub.ai.schemas import AIGuardUpdateSchema, PlaybookPatchSchema, PlaybookSaveSchema
from hub.core.app_factory import get_ctx
from hub.core.errors import NotFoundError

router = APIRouter(prefix="/api", tags=["ai"])


@router.post("/ai-guard/pause-all")
async def pause_all_ai(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return ctx.ai_guard.set_global_paused(True)


@router.post("/ai-guard/resume-all")
async def resume_all_ai(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return ctx.ai_guard.set_global_paused(False)


@router.put("/accounts/{account_id}/ai-guard")
@router.post("/accounts/{account_id}/ai-guard")
async def update_account_ai_guard(account_id: str, payload: AIGuardUpdateSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    res = ctx.ai_guard.set_account_guard(
        account_id,
        ai_readonly=payload.ai_readonly,
        ai_paused=payload.ai_paused,
        ai_allowed_domains=payload.ai_allowed_domains,
    )
    return {"ok": True, "account": res}


@router.get("/ai-leases")
async def list_ai_leases(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, "leases": ctx.ai_guard.get_active_leases()}


@router.get("/audit-feed")
async def list_audit_feed(
    request: Request,
    limit: int = 100,
    account_id: str = "",
    status: str = "",
    tool_name: str = "",
    q: str = "",
    since: float = 0.0,
    until: float = 0.0,
) -> dict[str, Any]:
    ctx = get_ctx(request)
    events = ctx.ai_guard.list_audit_events(
        limit=limit,
        account_id=account_id,
        status=status,
        tool_name=tool_name,
        q=q,
        since=since,
        until=until,
    )
    return {"ok": True, "events": events, "global_ai_paused": ctx.ai_guard.is_global_paused()}


@router.delete("/audit-feed")
async def clear_audit_feed(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    deleted = ctx.ai_guard.clear_audit_events()
    return {"ok": True, "deleted": deleted}


@router.get("/audit-feed/export")
async def export_audit_feed(
    request: Request,
    fmt: str = "csv",
    limit: int = 1000,
    account_id: str = "",
    status: str = "",
    q: str = "",
    since: float = 0.0,
    until: float = 0.0,
) -> Response:
    ctx = get_ctx(request)
    events = ctx.ai_guard.list_audit_events(
        limit=limit,
        account_id=account_id,
        status=status,
        q=q,
        since=since,
        until=until,
    )
    if fmt.lower() == "json":
        data = json.dumps(events, ensure_ascii=False, indent=2).encode("utf-8")
        return Response(
            content=data,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="handoff-audit.json"'},
        )
    data = ctx.ai_guard.export_audit_csv(events)
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="handoff-audit.csv"'},
    )


@router.get("/playbooks/templates")
async def list_playbook_templates(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, "templates": ctx.playbooks.list_templates()}


@router.get("/playbooks")
async def list_playbooks(request: Request, site: str = "", account_id: str = "") -> dict[str, Any]:
    ctx = get_ctx(request)
    if account_id:
        acc = ctx.accounts.get_account(account_id)
        items = ctx.playbooks.list_for_account(account_id, account_url=(acc or {}).get("app_url", ""))
    else:
        items = ctx.playbooks.list_all()
    if site:
        s_low = site.strip().lower()
        items = [p for p in items if s_low in p["site"].lower()]
    return {"ok": True, "playbooks": items}


@router.get("/accounts/{account_id}/playbooks")
async def list_account_playbooks(account_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    acc = ctx.accounts.get_account(account_id)
    if acc is None:
        raise NotFoundError("账号不存在")
    return {"ok": True, "playbooks": ctx.playbooks.list_for_account(account_id, account_url=acc.get("app_url", ""))}


@router.post("/playbooks")
async def save_playbook(payload: PlaybookSaveSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    acc_id = payload.account_id or (payload.account_ids[0] if payload.account_ids else "")
    pb = ctx.playbooks.save(
        name=payload.name,
        description=payload.description,
        content=payload.content,
        account_id=acc_id,
        site=payload.site,
        scope=payload.scope,
        source=payload.source,
        slug=payload.slug or None,
        status=payload.status,
    )
    return {"ok": True, "playbook": pb}


@router.get("/playbooks/{site}/{slug}")
async def get_playbook(site: str, slug: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    pb = ctx.playbooks.get(site, slug)
    if pb is None:
        raise NotFoundError("手册不存在")
    return {"ok": True, "playbook": pb}


@router.put("/playbooks/{site}/{slug}")
@router.patch("/playbooks/{site}/{slug}")
async def update_playbook(site: str, slug: str, payload: PlaybookPatchSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    existing = ctx.playbooks.get(site, slug)
    if existing is None:
        raise NotFoundError("手册不存在")
    if payload.status == "verified" and payload.content is None and payload.name is None:
        return {"ok": True, "playbook": ctx.playbooks.verify(site, slug)}
    acc_id = payload.account_id if payload.account_id is not None else (
        payload.account_ids[0] if payload.account_ids else existing["account_id"]
    )
    pb = ctx.playbooks.save(
        name=payload.name or existing["name"],
        description=payload.description if payload.description is not None else existing["description"],
        content=payload.content if payload.content is not None else existing["content"],
        account_id=acc_id,
        site=existing["site"],
        scope=payload.scope or existing["scope"],
        source="user",
        slug=existing["slug"],
        status=payload.status or existing["status"],
    )
    return {"ok": True, "playbook": pb}


@router.post("/playbooks/{site}/{slug}/verify")
async def verify_playbook(site: str, slug: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return {"ok": True, "playbook": ctx.playbooks.verify(site, slug)}


@router.delete("/playbooks/{site}/{slug}")
async def delete_playbook(site: str, slug: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    if not ctx.playbooks.delete(site, slug):
        raise NotFoundError("手册不存在")
    return {"ok": True, "deleted": True}


@router.post("/mcp/warmup")
async def warmup_mcp() -> dict[str, Any]:
    from hub.mcp.playwright_pool import warmup_playwright_mcp

    return warmup_playwright_mcp()
