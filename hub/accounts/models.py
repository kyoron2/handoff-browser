"""账号模块 ORM 表定义，精确映射既有 vault.db 的 4 张表。

包含：accounts、proxy_profiles、workspace_sets、recent_launches。
"""

from __future__ import annotations

from sqlalchemy import Float, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from hub.core.database import Base


class Account(Base):
    """独立浏览器窗口账号与 DPAPI 加密敏感凭据表。"""

    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tier: Mapped[str] = mapped_column(Text, nullable=False, default="cold")
    browser: Mapped[str] = mapped_column(Text, nullable=False, default="edge")
    proxy_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    proxy_profile_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    app_url: Mapped[str] = mapped_column(Text, nullable=False, default="https://mail.google.com")
    color: Mapped[str] = mapped_column(Text, nullable=False, default="#3b82f6")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    password_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    totp_secret_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    backup_codes_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    extra_keys_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pinned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tags: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    ai_readonly: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ai_paused: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ai_allowed_domains: Mapped[str] = mapped_column(Text, nullable=False, default="")
    quick_urls: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    last_launched_at: Mapped[float | None] = mapped_column(Float, nullable=True, default=0.0)
    last_opened_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    open_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)


class ProxyProfile(Base):
    """可复用的全局代理预设表（API 对外始终脱敏凭据）。"""

    __tablename__ = "proxy_profiles"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    proxy_url: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)


class RecentLaunch(Base):
    """窗口启动历史表，用于恢复昨日活跃窗口与统计高频账号。"""

    __tablename__ = "recent_launches"
    __table_args__ = (Index("idx_recent_launches_at", "opened_at", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(Text, nullable=False)
    opened_at: Mapped[float] = mapped_column(Float, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False, default="normal")


class WorkspaceSet(Base):
    """情景组（工作集）表，将多个独立窗口分组以便一键启动或停止。"""

    __tablename__ = "workspace_sets"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    account_ids: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    color: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
