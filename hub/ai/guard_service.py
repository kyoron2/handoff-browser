"""AI 护栏裁决、跨进程租约（带 holder_pid 活体检测）与操作审计服务。

关键安全修正：
1. 全局急停独立存储在 ``settings.global_ai_paused``，绝不批量覆写单账号 ``ai_paused``；
2. 租约记录 ``holder_pid``，发现持有进程已崩溃时立即抢占释放，告别 100s 假死；
3. 导出 CSV 自动中和公式注入字符（``= + - @ \\t \\r``）。
"""

from __future__ import annotations

import asyncio
import csv
import fnmatch
import io
import json
import os
import time
import uuid
from typing import Any
from urllib.parse import urlparse

import psutil
from sqlalchemy import delete, func, or_, select

from hub.accounts.models import Account
from hub.accounts.schemas import is_url_allowed_by_domains, normalize_allowed_domains
from hub.ai.models import AILease, AuditLog, HitlApproval, HitlRule
from hub.browser.proxy import redact_proxy_url
from hub.core.database import Database
from hub.core.errors import ConflictError, GuardrailBlockedError, NotFoundError, ValidationError
from hub.system.models import Setting

VALID_HITL_ACTION_TYPES = frozenset({"click_keyword", "file_upload", "evaluate", "tool"})
_HITL_CLICK_TOOLS = frozenset({"browser_click", "browser_press_key", "browser_fill_form", "browser_type"})
_HITL_UPLOAD_TOOLS = frozenset({"browser_file_upload"})
_HITL_EVAL_TOOLS = frozenset({"browser_evaluate", "browser_run_code_unsafe"})
_SENSITIVE_ARG_KEYS = frozenset({"password", "passphrase", "secret", "totp_secret", "token", "api_key"})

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
        return {
            "ok": True,
            "global_ai_paused": paused,
            "affected_accounts": total,
            "affected": total,
            "updated": total,
        }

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
        # 导航、登录接力与修改默认网址类工具强校验域名白名单（堵住 request_login / complete_login / update_account+open_account 绕过）。
        allowed_csv = str(account.get("ai_allowed_domains") or "").strip()
        if allowed_csv and tool_name in (
            "browser_navigate",
            "open_url_in_account",
            "open_account",
            "request_login",
            "complete_login",
            "update_account",
        ):
            raw_args = args or {}
            if tool_name == "update_account":
                target_url = str(raw_args.get("app_url") or "").strip()
            elif tool_name == "open_account":
                target_url = str(raw_args.get("url") or account.get("app_url") or "").strip()
            else:
                target_url = str(raw_args.get("url") or raw_args.get("start_url") or "").strip()
            if target_url and target_url.lower() != "about:blank":
                ok, reason = is_url_allowed_by_domains(target_url, allowed_csv)
                if not ok:
                    raise GuardrailBlockedError(
                        f"域名「{reason}」不在窗口「{label}」的 AI 允许白名单（{allowed_csv}）内",
                        error_code="blocked_domain",
                    )

    # ── 高危动作实时人工审批（HITL Action Gate） ────────────────────────────

    @staticmethod
    def _hitl_rule_dict(row: HitlRule) -> dict[str, Any]:
        return {
            "id": row.id,
            "name": row.name,
            "account_id": row.account_id or "",
            "domain_pattern": row.domain_pattern or "",
            "action_type": row.action_type,
            "match_pattern": row.match_pattern or "",
            "enabled": bool(row.enabled),
            "timeout_sec": int(row.timeout_sec or 60),
            "created_at": float(row.created_at),
            "updated_at": float(row.updated_at),
        }

    @staticmethod
    def _hitl_approval_dict(row: HitlApproval, *, now: float | None = None) -> dict[str, Any]:
        cur = time.time() if now is None else now
        remaining = max(0, int(round(float(row.expires_at) - cur))) if row.status == "pending" else 0
        return {
            "id": row.id,
            "account_id": row.account_id or "",
            "account_label": row.account_label or "",
            "rule_id": row.rule_id or "",
            "rule_name": row.rule_name or "",
            "tool_name": row.tool_name,
            "action_type": row.action_type or "",
            "domain": row.domain or "",
            "summary": row.summary or "",
            "args_preview": row.args_preview or "",
            "status": row.status,
            "decision_note": row.decision_note or "",
            "created_at": float(row.created_at),
            "expires_at": float(row.expires_at),
            "decided_at": float(row.decided_at or 0.0),
            "remaining_sec": remaining,
        }

    @staticmethod
    def _sanitize_args_for_hitl(args: dict[str, Any] | None) -> str:
        clean: dict[str, Any] = {}
        for k, v in (args or {}).items():
            if k == "account":
                continue
            if str(k).lower() in _SENSITIVE_ARG_KEYS:
                clean[k] = "***"
            else:
                text = redact_proxy_url(str(v))
                clean[k] = text[:160] + ("…" if len(text) > 160 else "")
        try:
            return json.dumps(clean, ensure_ascii=False)[:480]
        except Exception:
            return str(clean)[:480]

    @staticmethod
    def _split_patterns(raw: str) -> list[str]:
        parts = [
            p.strip()
            for chunk in (raw or "").replace("，", ",").replace("\n", ",").split(",")
            for p in [chunk]
        ]
        return [p for p in parts if p]

    def list_hitl_rules(self, *, account_id: str = "", enabled_only: bool = False) -> list[dict[str, Any]]:
        stmt = select(HitlRule)
        if account_id:
            stmt = stmt.where(or_(HitlRule.account_id == account_id, HitlRule.account_id == ""))
        if enabled_only:
            stmt = stmt.where(HitlRule.enabled == 1)
        stmt = stmt.order_by(HitlRule.created_at.desc())
        with self.db.session() as sess:
            rows = sess.execute(stmt).scalars().all()
            return [self._hitl_rule_dict(r) for r in rows]

    def save_hitl_rule(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValidationError("高危审批规则名称不能为空")
        action_type = str(data.get("action_type") or "click_keyword").strip().lower()
        if action_type not in VALID_HITL_ACTION_TYPES:
            raise ValidationError(f"不支持的高危动作类型：{action_type}（仅支持 {', '.join(sorted(VALID_HITL_ACTION_TYPES))}）")
        match_pattern = str(data.get("match_pattern") or "").strip()
        if action_type in ("click_keyword", "tool") and not match_pattern:
            raise ValidationError("click_keyword / tool 类型规则必须填写匹配关键词或工具名")
        domain_pattern = str(data.get("domain_pattern") or "").strip()
        account_id = str(data.get("account_id") or "").strip()
        timeout_sec = max(5, min(600, int(data.get("timeout_sec") or 60)))
        enabled = 1 if data.get("enabled", True) else 0
        rule_id = str(data.get("id") or "").strip() or uuid.uuid4().hex[:12]
        now = time.time()

        with self.db.session() as sess:
            if account_id and sess.get(Account, account_id) is None:
                raise NotFoundError(f"账号不存在：{account_id}")
            existing = sess.get(HitlRule, rule_id)
            if existing is not None:
                existing.name = name
                existing.account_id = account_id
                existing.domain_pattern = domain_pattern
                existing.action_type = action_type
                existing.match_pattern = match_pattern
                existing.enabled = enabled
                existing.timeout_sec = timeout_sec
                existing.updated_at = now
                sess.flush()
                return self._hitl_rule_dict(existing)
            row = HitlRule(
                id=rule_id,
                name=name,
                account_id=account_id,
                domain_pattern=domain_pattern,
                action_type=action_type,
                match_pattern=match_pattern,
                enabled=enabled,
                timeout_sec=timeout_sec,
                created_at=now,
                updated_at=now,
            )
            sess.add(row)
            sess.flush()
            return self._hitl_rule_dict(row)

    def delete_hitl_rule(self, rule_id: str) -> bool:
        with self.db.session() as sess:
            row = sess.get(HitlRule, str(rule_id))
            if row is None:
                return False
            sess.delete(row)
            return True

    def _url_matches_rule_domains(self, target_url: str, domain_pattern: str) -> bool:
        patterns = self._split_patterns(domain_pattern)
        if not patterns:
            return True
        raw_url = (target_url or "").strip().lower()
        if not raw_url:
            return False
        parsed = urlparse(raw_url if "://" in raw_url else f"https://{raw_url}")
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        for pat in patterns:
            p = pat.lower().lstrip("*.")
            if not p:
                continue
            if host and (host == p or host.endswith("." + p)):
                return True
            if p in raw_url:
                return True
        return False

    def match_hitl_rule(
        self,
        account: dict[str, Any] | None,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        current_url: str = "",
    ) -> dict[str, Any] | None:
        """检查当前工具调用是否命中任一已启用的高危审批规则。"""
        acc_id = str((account or {}).get("id") or "")
        rules = self.list_hitl_rules(account_id=acc_id, enabled_only=True)
        if not rules:
            return None

        arg_map = args or {}
        effective_url = str(arg_map.get("url") or current_url or (account or {}).get("app_url") or "").strip()

        # 构造用于点击/表单关键词匹配的文本视图。
        searchable_parts = [
            str(arg_map.get(k) or "")
            for k in ("element", "text", "label", "ref", "selector", "name", "key", "value", "values")
        ]
        searchable_blob = " ".join(searchable_parts).lower()

        for rule in rules:
            if rule["account_id"] and rule["account_id"] != acc_id:
                continue
            if rule["domain_pattern"] and not self._url_matches_rule_domains(effective_url, rule["domain_pattern"]):
                continue
            atype = rule["action_type"]
            if atype == "file_upload" and tool_name in _HITL_UPLOAD_TOOLS:
                return rule
            if atype == "evaluate" and tool_name in _HITL_EVAL_TOOLS:
                return rule
            if atype == "click_keyword" and tool_name in _HITL_CLICK_TOOLS:
                keywords = [kw.lower() for kw in self._split_patterns(rule["match_pattern"])]
                if keywords and any(kw in searchable_blob for kw in keywords):
                    return rule
            if atype == "tool":
                tool_pats = self._split_patterns(rule["match_pattern"])
                if any(fnmatch.fnmatch(tool_name.lower(), pat.lower()) for pat in tool_pats):
                    return rule
        return None

    def create_hitl_approval(
        self,
        account: dict[str, Any] | None,
        rule: dict[str, Any],
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        current_url: str = "",
    ) -> dict[str, Any]:
        """创建一条待审批记录并写入审计日志。"""
        now = time.time()
        timeout_sec = max(5, min(600, int(rule.get("timeout_sec") or 60)))
        acc_id = str((account or {}).get("id") or "")
        acc_label = str((account or {}).get("label") or acc_id or "全局")
        raw_url = str((args or {}).get("url") or current_url or (account or {}).get("app_url") or "").strip()
        domain = redact_proxy_url(raw_url)[:200]
        args_preview = self._sanitize_args_for_hitl(args)
        summary = f"命中规则「{rule['name']}」({rule['action_type']})：{tool_name}"
        if (args or {}).get("element"):
            summary += f" · 目标 {str((args or {}).get('element'))[:80]}"

        approval_id = uuid.uuid4().hex[:12]
        with self.db.session() as sess:
            row = HitlApproval(
                id=approval_id,
                account_id=acc_id,
                account_label=acc_label,
                rule_id=str(rule.get("id") or ""),
                rule_name=str(rule.get("name") or ""),
                tool_name=str(tool_name),
                action_type=str(rule.get("action_type") or ""),
                domain=domain,
                summary=summary[:300],
                args_preview=args_preview,
                status="pending",
                decision_note="",
                created_at=now,
                expires_at=now + timeout_sec,
                decided_at=0.0,
            )
            sess.add(row)
            sess.flush()
            out = self._hitl_approval_dict(row, now=now)

        self.append_audit(
            account_id=acc_id,
            account_label=acc_label,
            tool_name=tool_name,
            action_type="hitl",
            status="hitl_pending",
            detail=f"[{approval_id}] {summary}",
        )
        return out

    def expire_stale_hitl_approvals(self) -> int:
        now = time.time()
        expired_items: list[tuple[str, str, str, str, str]] = []
        with self.db.session() as sess:
            rows = sess.execute(
                select(HitlApproval).where(HitlApproval.status == "pending", HitlApproval.expires_at <= now)
            ).scalars().all()
            for r in rows:
                r.status = "expired"
                r.decided_at = now
                r.decision_note = "审批超时自动拦截"
                expired_items.append((r.id, r.account_id, r.account_label, r.tool_name, r.rule_name))
        for aid, acc_id, acc_label, tool_name, rule_name in expired_items:
            self.append_audit(
                account_id=acc_id,
                account_label=acc_label,
                tool_name=tool_name,
                action_type="hitl",
                status="hitl_timeout",
                detail=f"[{aid}] 规则「{rule_name}」等待人工审批超时自动拒绝",
            )
        return len(expired_items)

    def count_pending_hitl_approvals(self) -> int:
        self.expire_stale_hitl_approvals()
        with self.db.session() as sess:
            return int(
                sess.execute(
                    select(func.count(HitlApproval.id)).where(HitlApproval.status == "pending")
                ).scalar()
                or 0
            )

    def list_hitl_approvals(
        self,
        *,
        status: str = "",
        account_id: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self.expire_stale_hitl_approvals()
        now = time.time()
        stmt = select(HitlApproval)
        if status:
            stmt = stmt.where(HitlApproval.status == status)
        if account_id:
            stmt = stmt.where(HitlApproval.account_id == account_id)
        stmt = stmt.order_by(HitlApproval.created_at.desc()).limit(max(1, min(int(limit), 200)))
        with self.db.session() as sess:
            rows = sess.execute(stmt).scalars().all()
            return [self._hitl_approval_dict(r, now=now) for r in rows]

    def get_hitl_approval(self, approval_id: str) -> dict[str, Any] | None:
        self.expire_stale_hitl_approvals()
        with self.db.session() as sess:
            row = sess.get(HitlApproval, str(approval_id))
            return self._hitl_approval_dict(row) if row is not None else None

    def decide_hitl_approval(
        self,
        approval_id: str,
        decision: str,
        *,
        note: str = "",
    ) -> dict[str, Any]:
        """人工裁决待审批高危动作：approve（放行）/ reject（拒绝）/ readonly（拒绝并切只读）。"""
        self.expire_stale_hitl_approvals()
        norm = str(decision or "").strip().lower()
        mapping = {
            "approve": "approved",
            "approved": "approved",
            "allow": "approved",
            "reject": "rejected",
            "rejected": "rejected",
            "deny": "rejected",
            "readonly": "readonly",
            "switch_readonly": "readonly",
        }
        target_status = mapping.get(norm)
        if not target_status:
            raise ValidationError("无效审批决策，仅支持 approve / reject / readonly")

        now = time.time()
        switched_readonly = False
        with self.db.session() as sess:
            row = sess.get(HitlApproval, str(approval_id))
            if row is None:
                raise NotFoundError(f"审批单不存在：{approval_id}")
            if row.status != "pending":
                raise ConflictError(f"该审批单已结束（当前状态：{row.status}）")
            row.status = target_status
            row.decision_note = str(note or "").strip()[:240]
            row.decided_at = now
            if target_status == "readonly" and row.account_id:
                acc_row = sess.get(Account, row.account_id)
                if acc_row is not None:
                    acc_row.ai_readonly = 1
                    acc_row.updated_at = now
                    switched_readonly = True
            sess.flush()
            out = self._hitl_approval_dict(row, now=now)

        audit_status = {
            "approved": "hitl_approved",
            "rejected": "hitl_rejected",
            "readonly": "hitl_readonly",
        }[target_status]
        action_desc = {
            "approved": "人工放行",
            "rejected": "人工拒绝",
            "readonly": "人工拒绝并切换窗口为只读模式",
        }[target_status]
        detail_msg = f"[{approval_id}] {action_desc}（规则：{out['rule_name']}）"
        if out["decision_note"]:
            detail_msg += f" · {out['decision_note']}"
        self.append_audit(
            account_id=out["account_id"],
            account_label=out["account_label"],
            tool_name=out["tool_name"],
            action_type="hitl",
            status=audit_status,
            detail=detail_msg,
        )
        out["switched_readonly"] = switched_readonly
        return out

    async def await_hitl_approval_async(
        self,
        approval_id: str,
        *,
        poll_interval: float = 0.2,
    ) -> dict[str, Any]:
        """挂起等待人工对指定 HITL 审批单做出裁决，超时或拒绝时抛出 GuardrailBlockedError。"""
        interval = max(0.05, min(1.0, float(poll_interval)))
        while True:
            item = self.get_hitl_approval(approval_id)
            if item is None:
                raise GuardrailBlockedError(f"审批单 {approval_id} 不存在，已默认拦截", error_code="hitl_rejected")
            st = item["status"]
            if st == "approved":
                return item
            if st == "rejected":
                note = f"（{item['decision_note']}）" if item.get("decision_note") else ""
                raise GuardrailBlockedError(
                    f"高危操作「{item['tool_name']}」已被人工拒绝{note}（规则：{item['rule_name']}）",
                    error_code="hitl_rejected",
                )
            if st == "readonly":
                raise GuardrailBlockedError(
                    f"高危操作「{item['tool_name']}」已被人工拒绝，且窗口「{item['account_label']}」已切换为只读模式",
                    error_code="hitl_readonly",
                )
            if st == "expired":
                raise GuardrailBlockedError(
                    f"高危操作「{item['tool_name']}」等待人工审批超时，已自动拦截（规则：{item['rule_name']}）",
                    error_code="hitl_timeout",
                )
            await asyncio.sleep(interval)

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
            if status == "blocked":
                stmt = stmt.where(
                    or_(
                        AuditLog.status == "blocked",
                        AuditLog.status.startswith("blocked_"),
                        AuditLog.status.in_(("hitl_rejected", "hitl_readonly", "hitl_timeout")),
                    )
                )
            else:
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
