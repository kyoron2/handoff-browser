"""浏览器模块 FastAPI 路由：独立窗口启停、清缓存、健康巡检、纯净登录与代理检测。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from hub.browser.proxy import (
    probe_proxy_exit_ip,
    probe_proxy_tcp,
    test_proxy_connectivity,
)
from hub.browser.schemas import (
    BatchAccountIdsSchema,
    BundleLaunchSchema,
    LaunchWindowSchema,
    OfficialLoginCancelSchema,
    OfficialLoginFinishSchema,
    OfficialLoginStartSchema,
    ProxyTestSchema,
)
from hub.core.app_factory import get_ctx
from hub.core.errors import NotFoundError, ValidationError

router = APIRouter(prefix="/api", tags=["browser"])


@router.post("/accounts/{account_id}/launch")
async def launch_account(account_id: str, payload: LaunchWindowSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    minimize: bool | None = False if payload.show else payload.minimize
    # 桌面端自身收到请求时严禁再次触发 IPC 自委托循环。
    res = ctx.browser.launch(
        account_id,
        mode=payload.mode,
        target_url=payload.url,
        enable_cdp=payload.enable_cdp,
        minimize=minimize,
        allow_delegate=False,
    )
    ctx.notify_accounts_changed()
    return res


@router.post("/accounts/{account_id}/stop")
async def stop_account(account_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    res = ctx.browser.stop(account_id)
    ctx.notify_accounts_changed()
    return res


@router.post("/accounts/{account_id}/clear-cache")
async def clear_account_cache(account_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    if ctx.accounts.get_account(account_id) is None:
        raise NotFoundError("账号不存在")
    return ctx.browser.clear_profile_cache(account_id)


@router.post("/accounts/clear-cache/batch")
async def batch_clear_cache(payload: BatchAccountIdsSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return ctx.browser.batch_clear_cache(payload.account_ids)


@router.post("/accounts/health/batch")
async def batch_health_check(payload: BatchAccountIdsSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    ids = payload.account_ids or [a["id"] for a in ctx.accounts.list_accounts()]
    return {"ok": True, "results": ctx.browser.batch_check_health(ids)}


@router.post("/accounts/launch-recent")
async def launch_recent_accounts(request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    recent = ctx.accounts.get_recent_accounts(days=2).get("recent", [])
    ids = [item["id"] for item in recent]
    return ctx.browser.launch_multiple(ids)


@router.post("/bundles/launch")
async def launch_bundle(payload: BundleLaunchSchema, request: Request) -> dict[str, Any]:
    """兼容按标签批量启动，底层统一复用 BrowserService.launch_multiple。"""
    ctx = get_ctx(request)
    ids = list(payload.account_ids)
    if payload.tag:
        ids.extend(a["id"] for a in ctx.accounts.list_accounts() if payload.tag in a["tags"])
    return ctx.browser.launch_multiple(ids, mode=payload.mode, enable_cdp=payload.enable_cdp)


@router.post("/bundles/stop")
async def stop_bundle(payload: BundleLaunchSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    ids = list(payload.account_ids)
    if payload.tag:
        ids.extend(a["id"] for a in ctx.accounts.list_accounts() if payload.tag in a["tags"])
    return ctx.browser.stop_multiple(ids)


@router.post("/official-login/start")
async def start_official_login(payload: OfficialLoginStartSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    proxy_url = payload.proxy_url.strip()
    if not proxy_url and payload.proxy_profile_id:
        prof = ctx.accounts.get_proxy_profile(payload.proxy_profile_id, include_raw_url=True)
        proxy_url = (prof or {}).get("proxy_url", "")
    settings = ctx.system.get_settings()
    browser = payload.browser or settings.get("default_browser", "edge")
    return ctx.browser.start_official_login(
        browser=browser,
        proxy_url=proxy_url,
        start_url=payload.start_url or payload.url,
    )


@router.get("/official-login/poll/{profile_id}")
async def poll_official_login(profile_id: str, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return ctx.browser.poll_official_login(profile_id)


@router.post("/official-login/finish")
async def finish_official_login(payload: OfficialLoginFinishSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    detected = ctx.browser.poll_official_login(payload.profile_id)
    email = (payload.email or detected.get("email") or "").strip()
    label = (payload.label or detected.get("name") or (email.split("@")[0] if email else "独立窗口")).strip()
    acc = ctx.accounts.create_account(
        {
            "id": payload.profile_id,
            "label": label,
            "email": email,
            "tier": payload.tier or "cold",
            "browser": payload.browser or "edge",
            "proxy_url": payload.proxy_url,
            "proxy_profile_id": payload.proxy_profile_id,
            "app_url": payload.app_url or "https://mail.google.com",
            "color": payload.color or "#3b82f6",
            "notes": payload.notes,
            "tags": payload.tags,
        }
    )
    ctx.accounts.touch_launched(acc["id"])
    ctx.notify_accounts_changed()
    return {"ok": True, "account": acc}


@router.post("/official-login/cancel")
async def cancel_official_login(payload: OfficialLoginCancelSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    return ctx.browser.cancel_official_login(payload.profile_id)


@router.get("/proxy/detect")
async def detect_local_proxy_candidates() -> dict[str, Any]:
    from hub.browser.proxy import probe_tcp_port

    candidates = []
    for port, label in ((7890, "Clash / FlClash"), (7897, "Clash Verge"), (10808, "v2rayN SOCKS"), (10809, "v2rayN HTTP")):
        ok, latency = probe_tcp_port("127.0.0.1", port, timeout=0.2)
        if ok:
            scheme = "socks5" if port == 10808 else "http"
            candidates.append({"label": label, "proxy_url": f"{scheme}://127.0.0.1:{port}", "latency_ms": latency})
    return {"ok": True, "candidates": candidates}


@router.post("/proxy/test")
async def test_proxy(payload: ProxyTestSchema, request: Request) -> dict[str, Any]:
    ctx = get_ctx(request)
    raw = (payload.proxy_url or "").strip()
    if not raw and payload.proxy_profile_id:
        prof = ctx.accounts.get_proxy_profile(payload.proxy_profile_id, include_raw_url=True)
        raw = (prof or {}).get("proxy_url", "")
    if not raw and payload.account_id:
        raw = ctx.accounts.resolve_proxy_for_account(payload.account_id)
    if not raw:
        raise ValidationError("请提供待测试的代理地址")
    if payload.check_exit_ip:
        return test_proxy_connectivity(raw, timeout=max(2.0, min(15.0, payload.timeout)))
    return {"ok": True, **probe_proxy_tcp(raw, timeout=max(1.0, min(8.0, payload.timeout)))}


@router.get("/flclash/probe")
async def legacy_proxy_exit_ip_probe(request: Request) -> dict[str, Any]:
    """兼容前端通用默认代理出口 IP 检测按钮（已脱离 flclash.py 规则模块）。"""
    ctx = get_ctx(request)
    s = ctx.system.get_settings()
    return probe_proxy_exit_ip(s.get("flclash_host", ""), s.get("flclash_port", ""))
