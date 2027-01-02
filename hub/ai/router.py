"""AI 模块 FastAPI 路由：全局急停、单窗口护栏、租约、审计流导出与 Playbooks 手册。"""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from hub.ai.schemas import (
    AIGuardUpdateSchema,
    HitlApprovalCreateSchema,
    HitlDecisionSchema,
    HitlRuleSaveSchema,
    PlaybookPatchSchema,
    PlaybookSaveSchema,
)
from hub.core.app_factory import get_ctx
from hub.core.errors import NotFoundError, ValidationError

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
    leases_map = ctx.ai_guard.get_active_leases()
    return {"ok": True, "leases": list(leases_map.values()), "leases_by_account": leases_map}


@router.delete("/accounts/{account_id}/ai-lease")
async def force_release_account_lease(account_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    released = ctx.ai_guard.release_lease(account_id)
    return {"ok": True, "account_id": account_id, "released": released}


# ── 高危动作实时人工审批（HITL Action Gate） ─────────────────────────────────


@router.get("/hitl/rules")
async def list_hitl_rules(request: Request, account_id: str = "") -> dict[str, Any]:
    ctx = get_ctx(request)
    rules = ctx.ai_guard.list_hitl_rules(account_id=account_id)
    return {"ok": True, "rules": rules, "count": len(rules)}


@router.post("/hitl/rules")
async def create_hitl_rule(payload: HitlRuleSaveSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    rule = ctx.ai_guard.save_hitl_rule(payload.model_dump())
    return {"ok": True, "rule": rule}


@router.put("/hitl/rules/{rule_id}")
async def update_hitl_rule(rule_id: str, payload: HitlRuleSaveSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    data = payload.model_dump()
    data["id"] = rule_id
    rule = ctx.ai_guard.save_hitl_rule(data)
    return {"ok": True, "rule": rule}


@router.delete("/hitl/rules/{rule_id}")
async def delete_hitl_rule(rule_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    if not ctx.ai_guard.delete_hitl_rule(rule_id):
        raise NotFoundError("审批规则不存在")
    return {"ok": True, "deleted": True}


@router.get("/hitl/approvals")
async def list_hitl_approvals(
    request: Request,
    status: str = "",
    account_id: str = "",
    limit: int = 50,
) -> dict[str, Any]:
    ctx = get_ctx(request)
    items = ctx.ai_guard.list_hitl_approvals(status=status, account_id=account_id, limit=limit)
    pending_count = ctx.ai_guard.count_pending_hitl_approvals()
    return {"ok": True, "approvals": items, "count": len(items), "pending_count": pending_count}


@router.post("/hitl/approvals")
async def create_hitl_approval_request(payload: HitlApprovalCreateSchema, request: Request) -> dict[str, Any]:
    """按已启用规则匹配并创建一条待人工审批卡片（支持真实联调与测试验证）。"""
    ctx = get_ctx(request)
    acc = ctx.accounts.get_account(payload.account_id) if payload.account_id else None
    rule: dict[str, Any] | None = None
    if payload.rule_id:
        rule = next((r for r in ctx.ai_guard.list_hitl_rules() if r["id"] == payload.rule_id), None)
        if rule is None:
            raise NotFoundError("指定的审批规则不存在")
    else:
        rule = ctx.ai_guard.match_hitl_rule(acc, payload.tool_name, payload.args, current_url=payload.current_url)
    if rule is None:
        return {"ok": True, "matched": False, "approval": None}
    approval = ctx.ai_guard.create_hitl_approval(
        acc, rule, payload.tool_name, payload.args, current_url=payload.current_url
    )
    return {"ok": True, "matched": True, "approval": approval}


@router.post("/hitl/approvals/{approval_id}/decide")
async def decide_hitl_approval(approval_id: str, payload: HitlDecisionSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    res = ctx.ai_guard.decide_hitl_approval(approval_id, payload.decision, note=payload.note)
    if res.get("switched_readonly"):
        ctx.notify_accounts_changed()
    return {"ok": True, "approval": res}


def _resolve_since_ts(since: float, since_hours: str) -> float:
    if since and since > 0:
        return float(since)
    raw = str(since_hours or "").strip()
    if not raw:
        return 0.0
    try:
        hours = float(raw)
        if hours > 0:
            return time.time() - hours * 3600.0
    except ValueError:
        return 0.0
    return 0.0


@router.get("/audit-feed")
async def list_audit_feed(
    request: Request,
    limit: int = 100,
    account_id: str = "",
    status: str = "",
    tool_name: str = "",
    tool: str = "",
    q: str = "",
    since: float = 0.0,
    since_hours: str = "",
    until: float = 0.0,
) -> dict[str, Any]:
    ctx = get_ctx(request)
    eff_tool = (tool_name or tool or "").strip()
    eff_since = _resolve_since_ts(since, since_hours)
    events = ctx.ai_guard.list_audit_events(
        limit=limit,
        account_id=account_id,
        status=status,
        tool_name=eff_tool,
        q=q,
        since=eff_since,
        until=until,
    )
    return {
        "ok": True,
        "events": events,
        "total": len(events),
        "global_ai_paused": ctx.ai_guard.is_global_paused(),
    }


@router.delete("/audit-feed")
async def clear_audit_feed(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    deleted = ctx.ai_guard.clear_audit_events()
    return {"ok": True, "deleted": deleted}


@router.get("/audit-feed/export")
async def export_audit_feed(
    request: Request,
    fmt: str = "",
    format: str = "",
    limit: int = 1000,
    account_id: str = "",
    status: str = "",
    tool_name: str = "",
    tool: str = "",
    q: str = "",
    since: float = 0.0,
    since_hours: str = "",
    until: float = 0.0,
) -> Response:
    ctx = get_ctx(request)
    eff_fmt = (format or fmt or "csv").strip().lower()
    eff_tool = (tool_name or tool or "").strip()
    eff_since = _resolve_since_ts(since, since_hours)
    events = ctx.ai_guard.list_audit_events(
        limit=limit,
        account_id=account_id,
        status=status,
        tool_name=eff_tool,
        q=q,
        since=eff_since,
        until=until,
    )
    if eff_fmt == "json":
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
async def list_playbooks(request: Request, site: str = "", account_id: str = "", q: str = "") -> dict[str, Any]:
    ctx = get_ctx(request)
    if account_id:
        acc = ctx.accounts.get_account(account_id)
        items = ctx.playbooks.list_for_account(account_id, account_url=(acc or {}).get("app_url", ""))
    else:
        items = ctx.playbooks.list_all()
    if site:
        s_low = site.strip().lower()
        items = [p for p in items if s_low in p["site"].lower()]
    if q:
        q_low = q.strip().lower()
        items = [
            p
            for p in items
            if q_low in p["name"].lower()
            or q_low in p["site"].lower()
            or q_low in p["description"].lower()
            or q_low in p["slug"].lower()
        ]
    return {"ok": True, "playbooks": items}


@router.get("/accounts/{account_id}/playbooks")
async def list_account_playbooks(account_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    acc = ctx.accounts.get_account(account_id)
    if acc is None:
        raise NotFoundError("账号不存在")
    return {"ok": True, "playbooks": ctx.playbooks.list_for_account(account_id, account_url=acc.get("app_url", ""))}


@router.post("/accounts/{account_id}/playbooks")
async def save_account_playbook(account_id: str, payload: PlaybookSaveSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    acc = ctx.accounts.get_account(account_id)
    if acc is None:
        raise NotFoundError("账号不存在")
    pb = ctx.playbooks.save(
        name=payload.name,
        description=payload.description,
        content=payload.content,
        account_id=account_id,
        site=payload.site or None,
        url=acc.get("app_url", ""),
        scope=payload.scope,
        source=payload.source,
        slug=payload.slug or None,
        status=payload.status,
    )
    return {"ok": True, "playbook": pb, "risk_warnings": pb.get("risk_warnings", [])}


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
    return {"ok": True, "playbook": pb, "risk_warnings": pb.get("risk_warnings", [])}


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
