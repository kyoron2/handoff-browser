"""FastAPI 应用工厂：组装 AppContext 依赖容器、Token 鉴权、异常映射与静态资源托管。

安全策略：
- 仅放行 ``/api/health`` 与静态资源，其余 ``/api/*`` 强制校验 ``X-Handoff-Token``；
- 请求体上限 2 MiB；
- 业务模块统一抛出 ``HubError``，由本层集中转换为 JSON 错误响应。
"""

from __future__ import annotations

import html
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from hub.accounts.service import AccountService
from hub.ai.guard_service import AIGuardService
from hub.ai.playbook_service import PlaybookService
from hub.browser.service import BrowserService
from hub.core.config import WEB_DIR
from hub.core.database import Database
from hub.core.errors import HubError
from hub.system.backup import BackupService
from hub.system.service import SystemService
from hub.system.updater import UpdateManager

MAX_JSON_BODY_BYTES = 2 * 1024 * 1024
_HEAD_TAG_RE = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)
_STATIC_MIME_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
}


def _inject_handoff_token(html_text: str, token: str) -> str:
    meta = f'\n  <meta name="handoff-token" content="{html.escape(token, quote=True)}" />'
    m = _HEAD_TAG_RE.search(html_text)
    if m:
        return html_text[: m.end()] + meta + html_text[m.end() :]
    return meta + "\n" + html_text


@dataclass
class AppContext:
    """运行期依赖容器，供 FastAPI 路由与 MCP Server 共享同一组服务实例。"""

    db: Database
    accounts: AccountService
    browser: BrowserService
    ai_guard: AIGuardService
    playbooks: PlaybookService
    backup: BackupService
    system: SystemService
    updater: UpdateManager = field(default_factory=UpdateManager)
    api_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    on_accounts_changed: Callable[[], None] | None = None
    on_show_window: Callable[[], None] | None = None
    on_pick_folder: Callable[[str], str] | None = None

    @classmethod
    def build(
        cls,
        db_path: Path | None = None,
        *,
        on_accounts_changed: Callable[[], None] | None = None,
        on_show_window: Callable[[], None] | None = None,
        on_pick_folder: Callable[[str], str] | None = None,
    ) -> AppContext:
        db = Database(db_path=db_path)
        accounts = AccountService(db)
        browser = BrowserService(db, accounts)
        ai_guard = AIGuardService(db)
        playbooks = PlaybookService(db)
        backup = BackupService(db, accounts, playbooks)
        system = SystemService(db, accounts, browser)
        return cls(
            db=db,
            accounts=accounts,
            browser=browser,
            ai_guard=ai_guard,
            playbooks=playbooks,
            backup=backup,
            system=system,
            on_accounts_changed=on_accounts_changed,
            on_show_window=on_show_window,
            on_pick_folder=on_pick_folder,
        )

    def notify_accounts_changed(self) -> None:
        if self.on_accounts_changed is not None:
            try:
                self.on_accounts_changed()
            except Exception:
                return


def get_ctx(request: Request) -> AppContext:
    """从 FastAPI Request 状态中提取 AppContext。"""
    return request.app.state.ctx


def create_app(
    ctx: AppContext | None = None,
    *,
    db_path: Path | None = None,
    web_dir: Path | None = None,
    on_accounts_changed: Callable[[], None] | None = None,
    on_show_window: Callable[[], None] | None = None,
    on_pick_folder: Callable[[str], str] | None = None,
) -> FastAPI:
    """创建并装配完整的 Handoff FastAPI 应用。"""
    app_ctx = ctx if ctx is not None else AppContext.build(
        db_path=db_path,
        on_accounts_changed=on_accounts_changed,
        on_show_window=on_show_window,
        on_pick_folder=on_pick_folder,
    )
    static_root = (web_dir if web_dir is not None else WEB_DIR).resolve()

    app = FastAPI(title="Handoff", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.ctx = app_ctx

    @app.exception_handler(HubError)
    async def _hub_error_handler(_request: Request, exc: HubError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"ok": False, "error": exc.message, "code": exc.error_code},
        )

    @app.exception_handler(ValueError)
    async def _value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": str(exc), "code": "validation_error"},
        )

    @app.middleware("http")
    async def _security_middleware(request: Request, call_next: Any) -> Response:
        path = request.url.path
        if path.startswith("/api/") and path != "/api/health":
            token = request.headers.get("X-Handoff-Token") or request.query_params.get("token") or ""
            if not secrets.compare_digest(token, app_ctx.api_token):
                return JSONResponse(
                    status_code=401,
                    content={"ok": False, "error": "Unauthorized: invalid X-Handoff-Token"},
                )
            content_len = request.headers.get("content-length")
            if content_len and content_len.isdigit() and int(content_len) > MAX_JSON_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"ok": False, "error": "请求体超过 2 MiB 限制"},
                )
        resp = await call_next(request)
        if path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
            resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        return resp

    # 注册 4 个垂直业务模块的路由。
    from hub.accounts.router import router as accounts_router
    from hub.ai.router import router as ai_router
    from hub.browser.router import router as browser_router
    from hub.system.router import router as system_router

    app.include_router(accounts_router)
    app.include_router(browser_router)
    app.include_router(ai_router)
    app.include_router(system_router)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"], include_in_schema=False)
    async def _api_not_found(rest: str) -> Response:
        return JSONResponse(status_code=404, content={"ok": False, "error": f"API endpoint not found: /api/{rest}"})

    @app.get("/", include_in_schema=False)
    async def _index() -> Response:
        index_file = static_root / "index.html"
        if not index_file.is_file():
            return HTMLResponse("<h1>Handoff UI missing</h1>", status_code=404)
        body = _inject_handoff_token(index_file.read_text(encoding="utf-8"), app_ctx.api_token)
        return HTMLResponse(body, headers={"Cache-Control": "no-store"})

    @app.get("/{asset_path:path}", include_in_schema=False)
    async def _static(asset_path: str) -> Response:
        if asset_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"ok": False, "error": "API endpoint not found"})
        if "\x00" in asset_path or "\\" in asset_path:
            return JSONResponse(status_code=403, content={"ok": False, "error": "Forbidden"})
        candidate = (static_root / asset_path).resolve()
        if not candidate.is_relative_to(static_root):
            return JSONResponse(status_code=403, content={"ok": False, "error": "Forbidden"})
        if candidate.is_file():
            return FileResponse(candidate, media_type=_STATIC_MIME_TYPES.get(candidate.suffix.lower()))
        return JSONResponse(status_code=404, content={"ok": False, "error": "Not found"})

    return app
