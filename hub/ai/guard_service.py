"""AI 护栏裁决、跨进程租约（带 holder_pid 活体检测）与操作审计服务。

关键安全修正：
1. 全局急停独立存储在 ``settings.global_ai_paused``，绝不批量覆写单账号 ``ai_paused``；
2. 租约记录 ``holder_pid``，发现持有进程已崩溃时立即抢占释放，告别 100s 假死；
3. 导出 CSV 自动中和公式注入字符（``= + - @ \\t \\r``）。
"""

from __future__ import annotations

import csv
import io
import os
import time
from typing import Any

import psutil
from sqlalchemy import delete, func, select

from hub.accounts.models import Account
from hub.accounts.schemas import is_url_allowed_by_domains, normalize_allowed_domains
from hub.ai.models import AILease, AuditLog
from hub.browser.proxy import redact_proxy_url
from hub.core.database import Database
from hub.core.errors import ConflictError, GuardrailBlockedError, NotFoundError, ValidationError
from hub.system.models import Setting

# 只读模式允许调用的 MCP 工具白名单（browser_tabs 需额外校验仅允许 list/select）。
READONLY_ALLOWED_TOOLS = frozenset(
    {
        "list_accounts",
        "list_tabs",
        "get_playbooks",
        "get_totp",
        "browser_snapshot",
        "browser_take_screenshot",
        "browser_console_messages",
        "browser_network_requests",
        "browser_network_request",
        "browser_tabs",
        "browser_find",
        "browser_wait_for",
    }
)


def csv_safe_cell(val: Any) -> str:
    """中和电子表格公式注入字符，防止导出的审计 CSV 被恶意触发。"""
    text = str(val if val is not None else "")
    stripped = text.lstrip(" ")
    if stripped and stripped[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return True
    try:
        return psutil.pid_exists(pid)
    except OSError:
        return False


class AIGuardService:
    """统一管理 AI 急停、单账号护栏、跨进程租约与审计流。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    def is_global_paused(self) -> bool:
        """读取独立的全局 AI 急停开关状态。"""
        with self.db.session() as sess:
            row = sess.get(Setting, "global_ai_paused")
            return bool(row is not None and row.value == "1")

    def set_global_paused(self, paused: bool) -> dict[str, Any]:
        """切换全局 AI 急停开关，绝不修改任何单账号自身的 ``ai_paused`` 设置。"""
        with self.db.session() as sess:
            row = sess.get(Setting, "global_ai_paused")
            val = "1" if paused else "0"
            if row is None:
                sess.add(Setting(key="global_ai_paused", value=val))
            else:
                row.value = val
            total = int(sess.execute(select(func.count(Account.id))).scalar() or 0)
        return {"ok": True, "global_ai_paused": paused, "affected_accounts": total}

    def set_account_guard(
        self,
        account_id: str,
        *,
        ai_readonly: bool | None = None,
        ai_paused: bool | None = None,
        ai_allowed_domains: str | list[str] | None = None,
    ) -> dict[str, Any]:
        """更新单个账号的 AI 只读 / 暂停 / 域名白名单设置。"""
        with self.db.session() as sess:
            row = sess.get(Account, str(account_id))
            if row is None:
                raise NotFoundError("账号不存在")
            if ai_readonly is not None:
                row.ai_readonly = 1 if ai_readonly else 0
            if ai_paused is not None:
                row.ai_paused = 1 if ai_paused else 0
            if ai_allowed_domains is not None:
                try:
                    row.ai_allowed_domains = normalize_allowed_domains(ai_allowed_domains)
                except ValueError as exc:
                    raise ValidationError(str(exc)) from exc
            row.updated_at = time.time()
            return {
                "id": row.id,
                "label": row.label,
                "ai_readonly": bool(row.ai_readonly),
                "ai_paused": bool(row.ai_paused),
                "ai_allowed_domains": row.ai_allowed_domains or "",
            }

    def check_tool_allowed(
        self,
        account: dict[str, Any] | None,
        tool_name: str,
        args: dict[str, Any] | None = None,
    ) -> None:
        """对所有 MCP 原生工具与 browser_* 工具执行统一护栏裁决。"""
        if self.is_global_paused():
            # 全局急停下仅允许查询账号清单，其余操作一律拦截。
            if tool_name != "list_accounts":
                raise GuardrailBlockedError("全局 AI 急停已开启，所有 AI 操作已暂停（请在桌面端或终端 handoff guard 恢复）")
        if account is None:
            return
        label = account.get("label") or account.get("id")
        if account.get("ai_paused"):
            raise GuardrailBlockedError(f"独立窗口「{label}」已暂停 AI 操控")
        if account.get("ai_readonly"):
            if tool_name not in READONLY_ALLOWED_TOOLS:
                raise GuardrailBlockedError(f"独立窗口「{label}」处于只读模式，禁止执行 {tool_name}")
            if tool_name == "browser_tabs":
                action = str((args or {}).get("action") or "list").strip().lower()
                if action not in ("list", "select"):
                    raise GuardrailBlockedError(f"只读模式下 browser_tabs 仅允许 list/select（拒绝 {action}）")
        # 导航类工具强校验域名白名单。
        allowed_csv = str(account.get("ai_allowed_domains") or "").strip()
        if allowed_csv and tool_name in ("browser_navigate", "open_url_in_account", "open_account"):
            target_url = str((args or {}).get("url") or "").strip()
            if target_url:
                ok, reason = is_url_allowed_by_domains(target_url, allowed_csv)
                if not ok:
                    raise GuardrailBlockedError(
                        f"域名「{reason}」不在窗口「{label}」的 AI 允许白名单（{allowed_csv}）内"
                    )

    # ── 跨进程 AI 租约（含 holder_pid 活体检测） ────────────────────────────

    def acquire_lease(
        self,
        account_id: str,
        holder_id: str,
        holder_label: str = "",
        tool_name: str = "",
        ttl_seconds: float = 100.0,
        holder_pid: int | None = None,
    ) -> dict[str, Any]:
        """获取或续期账号租约；若旧持有者已过期或进程已死亡，立即抢占释放。"""
        now = time.time()
        pid = int(holder_pid if holder_pid is not None else os.getpid())
        expires = now + max(10.0, float(ttl_seconds))
        with self.db.session() as sess:
            existing = sess.get(AILease, str(account_id))
            if existing is not None:
                is_same = existing.holder_id == holder_id
                expired = existing.expires_at <= now
                dead = existing.holder_pid > 0 and not _is_pid_alive(existing.holder_pid)
                if not is_same and not expired and not dead:
                    raise ConflictError(
                        f"该窗口正被另一个 AI 会话占用（{existing.holder_label or existing.holder_id}，工具 {existing.tool_name}）"
                    )
                existing.holder_id = holder_id
                existing.holder_label = holder_label
                existing.holder_pid = pid
                existing.tool_name = tool_name
                existing.acquired_at = now if not is_same else existing.acquired_at
                existing.expires_at = expires
                return self._lease_dict(existing)
            lease = AILease(
                account_id=str(account_id),
                holder_id=holder_id,
                holder_label=holder_label,
                holder_pid=pid,
                tool_name=tool_name,
                acquired_at=now,
                expires_at=expires,
            )
            sess.add(lease)
            return self._lease_dict(lease)

    def release_lease(self, account_id: str, holder_id: str | None = None) -> bool:
        with self.db.session() as sess:
            existing = sess.get(AILease, str(account_id))
            if existing is None:
                return False
            if holder_id is not None and existing.holder_id != holder_id:
                return False
            sess.delete(existing)
            return True

    def get_active_leases(self) -> dict[str, dict[str, Any]]:
        """返回当前所有活跃且持有进程存活的租约，顺便清理过期/死进程记录。"""
        now = time.time()
        active: dict[str, dict[str, Any]] = {}
        with self.db.session() as sess:
            rows = sess.execute(select(AILease)).scalars().all()
            for row in rows:
                dead = row.holder_pid > 0 and not _is_pid_alive(row.holder_pid)
                if row.expires_at <= now or dead:
                    sess.delete(row)
                else:
                    active[row.account_id] = self._lease_dict(row)
        return active

    @staticmethod
    def _lease_dict(row: AILease) -> dict[str, Any]:
        return {
            "account_id": row.account_id,
            "holder_id": row.holder_id,
            "holder_label": row.holder_label,
            "holder_pid": int(row.holder_pid or 0),
            "tool_name": row.tool_name,
            "acquired_at": float(row.acquired_at),
            "expires_at": float(row.expires_at),
        }

    # ── 审计日志与防公式注入导出 ────────────────────────────────────────────

    def append_audit(
        self,
        *,
        account_id: str,
        account_label: str = "",
        tool_name: str,
        action_type: str = "tool",
        status: str = "ok",
        detail: str = "",
        duration_ms: float = 0.0,
    ) -> int:
        safe_detail = redact_proxy_url(str(detail or ""))[:600]
        with self.db.session() as sess:
            row = AuditLog(
                ts=time.time(),
                account_id=str(account_id or ""),
                account_label=str(account_label or ""),
                tool_name=str(tool_name or ""),
                action_type=str(action_type or "tool"),
                status=str(status or "ok"),
                detail=safe_detail,
                duration_ms=round(float(duration_ms or 0.0), 1),
            )
            sess.add(row)
            sess.flush()
            return int(row.id)

    def list_audit_events(
        self,
        *,
        limit: int = 100,
        account_id: str = "",
        status: str = "",
        tool_name: str = "",
        q: str = "",
        since: float = 0.0,
        until: float = 0.0,
    ) -> list[dict[str, Any]]:
        stmt = select(AuditLog)
        if account_id:
            stmt = stmt.where(AuditLog.account_id == account_id)
        if status:
            stmt = stmt.where(AuditLog.status == status)
        if tool_name:
            stmt = stmt.where(AuditLog.tool_name.contains(tool_name))
        if since > 0:
            stmt = stmt.where(AuditLog.ts >= since)
        if until > 0:
            stmt = stmt.where(AuditLog.ts <= until)
        if q:
            stmt = stmt.where(
                AuditLog.detail.contains(q)
                | AuditLog.tool_name.contains(q)
                | AuditLog.account_label.contains(q)
            )
        stmt = stmt.order_by(AuditLog.ts.desc(), AuditLog.id.desc()).limit(max(1, min(int(limit), 2000)))
        with self.db.session() as sess:
            rows = sess.execute(stmt).scalars().all()
            return [
                {
                    "id": r.id,
                    "ts": float(r.ts),
                    "account_id": r.account_id,
                    "account_label": r.account_label,
                    "tool_name": r.tool_name,
                    "action_type": r.action_type,
                    "status": r.status,
                    "detail": r.detail,
                    "duration_ms": float(r.duration_ms),
                }
                for r in rows
            ]

    def clear_audit_events(self) -> int:
        with self.db.session() as sess:
            res = sess.execute(delete(AuditLog))
            return int(res.rowcount or 0)

    def export_audit_csv(self, events: list[dict[str, Any]]) -> bytes:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "ts", "account_id", "account_label", "tool_name", "action_type", "status", "duration_ms", "detail"])
        for ev in events:
            writer.writerow(
                [
                    csv_safe_cell(ev.get("id", "")),
                    csv_safe_cell(ev.get("ts", "")),
                    csv_safe_cell(ev.get("account_id", "")),
                    csv_safe_cell(ev.get("account_label", "")),
                    csv_safe_cell(ev.get("tool_name", "")),
                    csv_safe_cell(ev.get("action_type", "")),
                    csv_safe_cell(ev.get("status", "")),
                    csv_safe_cell(ev.get("duration_ms", "")),
                    csv_safe_cell(ev.get("detail", "")),
                ]
            )
        return ("\ufeff" + buf.getvalue()).encode("utf-8")
