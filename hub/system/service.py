"""系统核心服务：设置读写、sqlite3.backup 安全数据目录迁移、OAuth 路由决策与只读诊断。"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import sqlite3
import sys
from pathlib import Path
from typing import Any

from hub import __version__
from hub.accounts.service import AccountService
from hub.browser.driver import detect_browsers
from hub.browser.service import BrowserService
from hub.core.config import (
    BASE_DIR,
    default_data_dir_for_base,
    read_user_config,
    scan_legacy_data_candidates,
    set_configured_data_dir,
)
from hub.core.database import Database
from hub.core.errors import ValidationError
from hub.system.models import Setting
from hub.system.schemas import DEFAULT_SETTINGS, INTERNAL_SETTINGS, normalize_setting_value


def _backup_sqlite_file(src_db: Path, dst_db: Path) -> None:
    """使用 sqlite3.backup 安全拷贝运行中的 WAL 数据库，严禁丢弃未刷盘写入。"""
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(src_db), timeout=15.0)
    dst_conn = sqlite3.connect(str(dst_db), timeout=15.0)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _copy_data_dir_contents(src_dir: Path, dst_dir: Path) -> dict[str, Any]:
    """安全迁移数据目录（vault.db 走 sqlite3.backup，profiles/ 走目录复制）。"""
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied_db = False
    src_db = src_dir / "vault.db"
    if src_db.is_file():
        _backup_sqlite_file(src_db, dst_dir / "vault.db")
        copied_db = True
    copied_profiles = 0
    src_profiles = src_dir / "profiles"
    dst_profiles = dst_dir / "profiles"
    if src_profiles.is_dir():
        dst_profiles.mkdir(parents=True, exist_ok=True)
        for child in src_profiles.iterdir():
            target = dst_profiles / child.name
            if child.is_dir():
                if not target.exists():
                    shutil.copytree(child, target)
                    copied_profiles += 1
            elif not target.exists():
                shutil.copy2(child, target)
    return {"copied_db": copied_db, "copied_profiles": copied_profiles}


def url_matches_patterns(url: str, patterns_text: str) -> bool:
    """检查目标 URL 是否命中任一非空、非注释的 OAuth 路由匹配规则。"""
    target = (url or "").strip().lower()
    if not target:
        return False
    for raw_line in (patterns_text or "").splitlines():
        pat = raw_line.strip()
        if pat and not pat.startswith("#") and pat.lower() in target:
            return True
    return False


def _probe_port(port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


class SystemService:
    """封装系统设置、安全目录迁移、路由规则与环境诊断。"""

    def __init__(self, db: Database, accounts: AccountService, browser: BrowserService) -> None:
        self.db = db
        self.accounts = accounts
        self.browser = browser

    def get_settings(self) -> dict[str, str]:
        with self.db.session() as sess:
            rows = sess.query(Setting).all()
            out = dict(DEFAULT_SETTINGS)
            for r in rows:
                out[r.key] = r.value
            return out

    def update_settings(self, updates: dict[str, Any], *, allow_internal: bool = False) -> dict[str, str]:
        if not isinstance(updates, dict):
            raise ValidationError("设置数据格式无效")
        normalized: dict[str, str] = {}
        for k, v in updates.items():
            if k not in DEFAULT_SETTINGS:
                continue
            if not allow_internal and k in INTERNAL_SETTINGS:
                continue
            try:
                normalized[k] = normalize_setting_value(k, v)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
        with self.db.session() as sess:
            for k, v in normalized.items():
                row = sess.get(Setting, k)
                if row is None:
                    sess.add(Setting(key=k, value=v))
                else:
                    row.value = v
        return self.get_settings()

    def get_data_dir_info(self) -> dict[str, Any]:
        cur = self.db.data_dir
        default_dir = default_data_dir_for_base(BASE_DIR).resolve()
        cfg = read_user_config()
        accounts_count = len(self.accounts.list_accounts())
        legacy = scan_legacy_data_candidates(cur, base_dir=BASE_DIR) if accounts_count == 0 else []
        return {
            "current": str(cur),
            "default": str(default_dir),
            "is_custom": bool(cfg.get("data_dir")),
            "legacy_candidates": legacy,
        }

    def change_data_dir(self, new_dir: str, *, migrate: bool = False) -> dict[str, Any]:
        old_dir = self.db.data_dir
        try:
            target = set_configured_data_dir(new_dir, update_globals=True)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        migrated_info = {}
        if migrate and old_dir.resolve() != target.resolve():
            migrated_info = _copy_data_dir_contents(old_dir, target)
        self.db.switch_db_path(target / "vault.db")
        return {
            "ok": True,
            "data_dir": str(target),
            "migrated": bool(migrate and migrated_info.get("copied_db")),
            "accounts_count": len(self.accounts.list_accounts()),
            **migrated_info,
        }

    def import_legacy_dir(self, source_dir: str) -> dict[str, Any]:
        src = Path(source_dir).expanduser().resolve()
        if not (src / "vault.db").is_file():
            raise ValidationError(f"指定目录中未找到 vault.db：{src}")
        res = _copy_data_dir_contents(src, self.db.data_dir)
        self.db.init_db()
        return {"ok": True, **res}

    def collect_doctor_report(self, *, port: int = 18420) -> dict[str, Any]:
        """生成纯只读、已脱敏的环境与资产诊断报告。"""
        browsers = detect_browsers()
        node_exe = shutil.which("node")
        npx_exe = shutil.which("npx")
        pw_mcp = shutil.which("playwright-mcp")
        accounts = self.accounts.list_accounts()
        total_mb = round(sum(self.browser.profile_size_mb(a["id"]) for a in accounts), 1)
        return {
            "ok": any(browsers.values()) and self.db.data_dir.is_dir(),
            "version": __version__,
            "python": {
                "version": platform.python_version(),
                "executable": sys.executable,
                "platform": platform.platform(),
            },
            "browsers": browsers,
            "playwright_mcp": {
                "available": bool(pw_mcp or (node_exe and npx_exe)),
                "node": node_exe,
                "npx": npx_exe,
                "playwright_mcp_bin": pw_mcp,
            },
            "data_dir": {
                "path": str(self.db.data_dir),
                "exists": self.db.data_dir.is_dir(),
                "vault_db_exists": self.db.db_path.is_file(),
            },
            "inventory": {
                "accounts_count": len(accounts),
                "proxy_profiles_count": len(self.accounts.list_proxy_profiles()),
                "workspace_sets_count": len(self.accounts.list_workspace_sets()),
            },
            "storage": {"total_mb": total_mb},
            "service": {
                "port": int(port),
                "listening": _probe_port(port),
                "url": f"http://127.0.0.1:{int(port)}/",
            },
        }
