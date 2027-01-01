"""轻量级应用依赖容器 AppContext（零 FastAPI / Uvicorn 顶层导入）。

供 CLI、MCP 服务端与 FastAPI 应用工厂共享同一组业务服务实例，
确保命令行与 MCP stdio 进程冷启动时无需加载 Web 框架开销。
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from hub.accounts.service import AccountService
from hub.ai.guard_service import AIGuardService
from hub.ai.playbook_service import PlaybookService
from hub.browser.service import BrowserService
from hub.core.database import Database
from hub.system.backup import BackupService
from hub.system.service import SystemService
from hub.system.updater import UpdateManager


@dataclass
class AppContext:
    """运行期依赖容器，供 CLI、FastAPI 路由与 MCP Server 共享同一组服务实例。"""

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
