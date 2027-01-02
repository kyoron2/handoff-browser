"""AI 模块 ORM 表定义：审计日志、带 PID 活体检测的 AI 租约与统一入库的 Playbooks 手册。

Playbook 主键固定为 ``f"{site}/{slug}"``，兼容前端账号抽屉按 ``pb.id.split('/')``
定位路由；启动期自动幂等导入历史 ``data/playbooks/**/*.md`` 文件。
"""

from __future__ import annotations

from sqlalchemy import Float, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from hub.core.database import Base


class AuditLog(Base):
    """AI / MCP 操控审计日志表。"""

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("idx_audit_log_ts", "ts", "id"),
        Index("idx_audit_log_account", "account_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[float] = mapped_column(Float, nullable=False)
    account_id: Mapped[str] = mapped_column(Text, nullable=False)
    account_label: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    action_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class AILease(Base):
    """跨进程 AI 租约表，记录 holder_pid 以支持崩溃进程租约即时抢占释放。"""

    __tablename__ = "ai_leases"

    account_id: Mapped[str] = mapped_column(Text, primary_key=True)
    holder_id: Mapped[str] = mapped_column(Text, nullable=False)
    holder_label: Mapped[str] = mapped_column(Text, nullable=False, default="")
    holder_pid: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    acquired_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)


class Playbook(Base):
    """站点与账号级可复用操作手册（统一存入 SQLite）。"""

    __tablename__ = "playbooks"
    __table_args__ = (
        Index("idx_playbooks_site_slug", "site", "slug"),
        Index("idx_playbooks_account", "account_id"),
    )

    # 严格采用 "{site}/{slug}" 格式以兼容前端路由与抽屉拆分逻辑。
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    account_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    site: Mapped[str] = mapped_column(Text, nullable=False, default="general")
    name: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    scope: Mapped[str] = mapped_column(Text, nullable=False, default="account")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="draft")
    source: Mapped[str] = mapped_column(Text, nullable=False, default="user")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    risk_flags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)


class HitlRule(Base):
    """高危动作实时人工审批（HITL Action Gate）拦截规则表。"""

    __tablename__ = "hitl_rules"
    __table_args__ = (Index("idx_hitl_rules_account", "account_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    account_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    domain_pattern: Mapped[str] = mapped_column(Text, nullable=False, default="")
    action_type: Mapped[str] = mapped_column(Text, nullable=False, default="click_keyword")
    match_pattern: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    timeout_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)


class HitlApproval(Base):
    """跨进程高危动作实时待审批队列（MCP 进程挂起等待，Web/CLI 人工审批）。"""

    __tablename__ = "hitl_approvals"
    __table_args__ = (
        Index("idx_hitl_approvals_status_created", "status", "created_at"),
        Index("idx_hitl_approvals_account", "account_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    account_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    account_label: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rule_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rule_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    action_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    domain: Mapped[str] = mapped_column(Text, nullable=False, default="")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    args_preview: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    decision_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)
    decided_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
