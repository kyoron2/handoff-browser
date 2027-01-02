"""账号模块核心业务服务：账号、标签、代理预设、情景组、最近启动与脱敏清单。

只依赖 core/ 与 system.models（单向依赖，严禁反向依赖 browser/ 或 ai/）。
代理 URL 在一切对外公开返回中默认脱敏，敏感凭据仅经专用 get_account_secrets 读取。
"""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from sqlalchemy import delete, func, select, update

from hub.accounts.models import Account, ProxyProfile, RecentLaunch, WorkspaceSet
from hub.accounts.schemas import (
    HEX_COLOR_RE,
    normalize_allowed_domains,
    normalize_quick_urls,
    normalize_tags,
    parse_quick_urls_json,
    parse_tags_json,
)
from hub.core.crypto import dpapi_decrypt, dpapi_encrypt, normalize_totp_secret
from hub.core.database import Database
from hub.core.errors import NotFoundError, ValidationError
from hub.browser.proxy import proxy_has_auth, redact_proxy_url, validate_proxy_url
from hub.system.models import Setting


def _validate_http_url(raw: str, *, allow_empty: bool = False) -> str:
    text = (raw or "").strip()
    if not text:
        if allow_empty:
            return ""
        raise ValidationError("网址不能为空")
    if text.lower() == "about:blank":
        return "about:blank"
    if not re.match(r"^https?://[^\s/]+", text, re.IGNORECASE):
        raise ValidationError(f"仅支持 http://、https:// 或 about:blank 网址：{text}")
    return text


class AccountService:
    """管理账号、标签、代理预设、情景组与启动记录的统一服务。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    def _row_to_public(self, row: Account) -> dict[str, Any]:
        raw_proxy = row.proxy_url or ""
        return {
            "id": row.id,
            "label": row.label,
            "email": row.email,
            "tier": row.tier,
            "browser": row.browser,
            "proxy_url": redact_proxy_url(raw_proxy),
            "proxy_has_auth": proxy_has_auth(raw_proxy),
            "proxy_profile_id": row.proxy_profile_id or "",
            "app_url": row.app_url,
            "color": row.color,
            "notes": row.notes,
            "has_password": bool(row.password_enc),
            "has_totp": bool(row.totp_secret_enc),
            "has_backup_codes": bool(row.backup_codes_enc),
            "has_extra_keys": bool(row.extra_keys_enc),
            "pinned": bool(row.pinned),
            "tags": parse_tags_json(row.tags),
            "ai_readonly": bool(row.ai_readonly),
            "ai_paused": bool(row.ai_paused),
            "ai_allowed_domains": row.ai_allowed_domains or "",
            "quick_urls": parse_quick_urls_json(row.quick_urls),
            "last_launched_at": float(row.last_launched_at or 0.0),
            "last_opened_at": float(row.last_opened_at or 0.0),
            "open_count": int(row.open_count or 0),
            "created_at": float(row.created_at),
            "updated_at": float(row.updated_at),
        }

    def _row_to_internal(self, row: Account) -> dict[str, Any]:
        data = self._row_to_public(row)
        data["_raw_proxy_url"] = row.proxy_url or ""
        return data

    def list_accounts(self) -> list[dict[str, Any]]:
        """返回全部账号的公开脱敏视图（置顶优先，其次按更新时间/标签排序）。"""
        with self.db.session() as sess:
            rows = sess.execute(
                select(Account).order_by(Account.pinned.desc(), Account.tier.desc(), Account.created_at.asc())
            ).scalars().all()
            return [self._row_to_public(r) for r in rows]

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        """按 ID 查询单个账号公开视图；不存在返回 None。"""
        with self.db.session() as sess:
            row = sess.get(Account, str(account_id))
            return self._row_to_public(row) if row is not None else None

    def get_account_internal(self, account_id: str) -> dict[str, Any] | None:
        """供内部浏览器启动器读取真实代理地址（严禁直接返回给 HTTP/MCP）。"""
        with self.db.session() as sess:
            row = sess.get(Account, str(account_id))
            return self._row_to_internal(row) if row is not None else None

    def resolve_account(self, query: str) -> dict[str, Any]:
        """按 ID 精确匹配、标签/邮箱忽略大小写匹配或唯一前缀解析账号。"""
        q = (query or "").strip()
        if not q:
            raise ValidationError("请指定账号 ID、名称或邮箱")
        accounts = self.list_accounts()
        for acc in accounts:
            if acc["id"] == q:
                return acc
        q_low = q.lower()
        for acc in accounts:
            if acc["label"].lower() == q_low or acc["email"].lower() == q_low:
                return acc
        matches = [a for a in accounts if a["id"].startswith(q) or a["label"].lower().startswith(q_low)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(f"{m['label']} ({m['id']})" for m in matches)
            raise ValidationError(f"账号匹配不唯一 '{q}'：{names}")
        raise NotFoundError(f"未找到账号：{q}")

    def get_account_secrets(self, account_id: str) -> dict[str, str]:
        """解密并返回指定账号的保险库凭据（仅限桌面本地保险库接口调用）。"""
        with self.db.session() as sess:
            row = sess.get(Account, str(account_id))
            if row is None:
                raise NotFoundError("账号不存在")
            return {
                "password": dpapi_decrypt(row.password_enc) if row.password_enc else "",
                "totp_secret": dpapi_decrypt(row.totp_secret_enc) if row.totp_secret_enc else "",
                "backup_codes": dpapi_decrypt(row.backup_codes_enc) if row.backup_codes_enc else "",
                "extra_keys": dpapi_decrypt(row.extra_keys_enc) if row.extra_keys_enc else "",
            }

    def resolve_proxy_for_account(self, account_id: str) -> str:
        """按优先级解析账号真实代理：账号自定义 > 绑定的代理预设 > 全局默认代理。"""
        with self.db.session() as sess:
            row = sess.get(Account, str(account_id))
            if row is None:
                return ""
            raw = (row.proxy_url or "").strip()
            if raw:
                return raw
            if row.proxy_profile_id:
                prof = sess.get(ProxyProfile, row.proxy_profile_id)
                if prof is not None and (prof.proxy_url or "").strip():
                    return prof.proxy_url.strip()
            host_row = sess.get(Setting, "flclash_host")
            port_row = sess.get(Setting, "flclash_port")
            host = (host_row.value if host_row else "").strip()
            port = (port_row.value if port_row else "").strip()
            if host and port:
                return f"http://{host}:{port}"
            return ""

    def create_account(self, data: dict[str, Any]) -> dict[str, Any]:
        """创建新账号并对可选敏感字段执行 DPAPI 加密。"""
        now = time.time()
        acc_id = str(data.get("id") or "").strip() or uuid.uuid4().hex[:12]
        if not re.match(r"^[a-zA-Z0-9_\-]{3,64}$", acc_id):
            raise ValidationError("账号 ID 格式非法")
        label = str(data.get("label") or "").strip() or "未命名窗口"
        email = str(data.get("email") or "").strip()
        tier = "hot" if str(data.get("tier") or "cold") == "hot" else "cold"
        browser = "chrome" if str(data.get("browser") or "edge") == "chrome" else "edge"
        proxy_url = self._safe_validate_proxy(data.get("proxy_url", ""))
        proxy_profile_id = str(data.get("proxy_profile_id") or "").strip()
        app_url = _validate_http_url(str(data.get("app_url") or "https://mail.google.com"))
        color = str(data.get("color") or "#3b82f6").strip()
        if not HEX_COLOR_RE.match(color):
            color = "#3b82f6"
        tags = normalize_tags(data.get("tags"))
        quick_urls = self._safe_normalize_quick_urls(data.get("quick_urls"))
        allowed_domains = self._safe_normalize_domains(data.get("ai_allowed_domains"))

        totp_raw = str(data.get("totp_secret") or "").strip()
        totp_norm = self._safe_normalize_totp(totp_raw) if totp_raw else ""

        with self.db.session() as sess:
            if sess.get(Account, acc_id) is not None:
                raise ValidationError(f"账号 ID 已存在：{acc_id}")
            row = Account(
                id=acc_id,
                label=label,
                email=email,
                tier=tier,
                browser=browser,
                proxy_url=proxy_url,
                proxy_profile_id=proxy_profile_id,
                app_url=app_url,
                color=color,
                notes=str(data.get("notes") or "").strip(),
                password_enc=dpapi_encrypt(str(data.get("password") or "")) if data.get("password") else "",
                totp_secret_enc=dpapi_encrypt(totp_norm) if totp_norm else "",
                backup_codes_enc=dpapi_encrypt(str(data.get("backup_codes") or "")) if data.get("backup_codes") else "",
                extra_keys_enc=dpapi_encrypt(str(data.get("extra_keys") or "")) if data.get("extra_keys") else "",
                pinned=1 if data.get("pinned") else 0,
                tags=json.dumps(tags, ensure_ascii=False),
                ai_readonly=1 if data.get("ai_readonly") else 0,
                ai_paused=1 if data.get("ai_paused") else 0,
                ai_allowed_domains=allowed_domains,
                quick_urls=json.dumps(quick_urls, ensure_ascii=False),
                last_launched_at=0.0,
                last_opened_at=0.0,
                open_count=0,
                created_at=now,
                updated_at=now,
            )
            sess.add(row)
            sess.flush()
            return self._row_to_public(row)

    def update_account(self, account_id: str, data: dict[str, Any]) -> dict[str, Any]:
        """更新账号指定字段，未传入字段保持不变；空串可显式清空对应凭据。"""
        with self.db.session() as sess:
            row = sess.get(Account, str(account_id))
            if row is None:
                raise NotFoundError("账号不存在")
            self._apply_account_updates(row, data)
            row.updated_at = time.time()
            sess.flush()
            return self._row_to_public(row)

    def _apply_account_updates(self, row: Account, data: dict[str, Any]) -> None:
        if "label" in data and data["label"] is not None:
            clean = str(data["label"]).strip()
            if not clean:
                raise ValidationError("账号名称不能为空")
            row.label = clean
        if "email" in data and data["email"] is not None:
            row.email = str(data["email"]).strip()
        if "tier" in data and data["tier"] is not None:
            row.tier = "hot" if str(data["tier"]) == "hot" else "cold"
        if "browser" in data and data["browser"] is not None:
            row.browser = "chrome" if str(data["browser"]) == "chrome" else "edge"
        if "proxy_url" in data and data["proxy_url"] is not None:
            incoming_proxy = str(data["proxy_url"]).strip()
            existing_raw = (row.proxy_url or "").strip()
            # 前端抽屉回填脱敏代理（含 ***@）时若用户未改动，绝不覆写破坏原代理凭据。
            if existing_raw and incoming_proxy and incoming_proxy == redact_proxy_url(existing_raw):
                pass
            else:
                row.proxy_url = self._safe_validate_proxy(incoming_proxy)
        if "proxy_profile_id" in data and data["proxy_profile_id"] is not None:
            row.proxy_profile_id = str(data["proxy_profile_id"]).strip()
        if "app_url" in data and data["app_url"] is not None:
            row.app_url = _validate_http_url(str(data["app_url"]))
        if "color" in data and data["color"] is not None:
            c = str(data["color"]).strip()
            if not HEX_COLOR_RE.match(c):
                raise ValidationError("颜色格式必须为 #RGB 或 #RRGGBB")
            row.color = c
        if "notes" in data and data["notes"] is not None:
            row.notes = str(data["notes"]).strip()
        if "pinned" in data and data["pinned"] is not None:
            row.pinned = 1 if data["pinned"] else 0
        if "tags" in data and data["tags"] is not None:
            row.tags = json.dumps(normalize_tags(data["tags"]), ensure_ascii=False)
        if "quick_urls" in data and data["quick_urls"] is not None:
            row.quick_urls = json.dumps(self._safe_normalize_quick_urls(data["quick_urls"]), ensure_ascii=False)
        if "ai_readonly" in data and data["ai_readonly"] is not None:
            row.ai_readonly = 1 if data["ai_readonly"] else 0
        if "ai_paused" in data and data["ai_paused"] is not None:
            row.ai_paused = 1 if data["ai_paused"] else 0
        if "ai_allowed_domains" in data and data["ai_allowed_domains"] is not None:
            row.ai_allowed_domains = self._safe_normalize_domains(data["ai_allowed_domains"])
        if "password" in data and data["password"] is not None:
            val = str(data["password"])
            row.password_enc = dpapi_encrypt(val) if val else ""
        if "totp_secret" in data and data["totp_secret"] is not None:
            raw_totp = str(data["totp_secret"]).strip()
            row.totp_secret_enc = dpapi_encrypt(self._safe_normalize_totp(raw_totp)) if raw_totp else ""
        if "backup_codes" in data and data["backup_codes"] is not None:
            val = str(data["backup_codes"])
            row.backup_codes_enc = dpapi_encrypt(val) if val else ""
        if "extra_keys" in data and data["extra_keys"] is not None:
            val = str(data["extra_keys"])
            row.extra_keys_enc = dpapi_encrypt(val) if val else ""

    def duplicate_account(self, account_id: str) -> dict[str, Any]:
        """复制账号配置（不复制敏感凭据与浏览器本地登录数据）。"""
        src = self.get_account_internal(account_id)
        if src is None:
            raise NotFoundError("账号不存在")
        return self.create_account(
            {
                "label": f"{src['label']} (副本)",
                "email": src["email"],
                "tier": src["tier"],
                "browser": src["browser"],
                "proxy_url": src["_raw_proxy_url"],
                "proxy_profile_id": src["proxy_profile_id"],
                "app_url": src["app_url"],
                "color": src["color"],
                "notes": src["notes"],
                "tags": src["tags"],
                "quick_urls": src["quick_urls"],
            }
        )

    def toggle_pin(self, account_id: str, pinned: bool | None = None) -> dict[str, Any]:
        with self.db.session() as sess:
            row = sess.get(Account, str(account_id))
            if row is None:
                raise NotFoundError("账号不存在")
            row.pinned = (0 if row.pinned else 1) if pinned is None else (1 if pinned else 0)
            row.updated_at = time.time()
            sess.flush()
            return self._row_to_public(row)

    def delete_account(self, account_id: str) -> bool:
        with self.db.session() as sess:
            row = sess.get(Account, str(account_id))
            if row is None:
                return False
            sess.delete(row)
            sess.execute(delete(RecentLaunch).where(RecentLaunch.account_id == account_id))
            return True

    def batch_update_accounts(self, account_ids: list[str], action: str, value: Any = None) -> dict[str, Any]:
        """批量执行置顶、加删标签、切换浏览器/代理预设或 AI 护栏开关。"""
        ids = [str(i).strip() for i in account_ids if str(i).strip()]
        if not ids:
            raise ValidationError("未选中任何账号")
        updated = 0
        now = time.time()
        with self.db.session() as sess:
            rows = sess.execute(select(Account).where(Account.id.in_(ids))).scalars().all()
            for row in rows:
                if action in ("pin", "unpin"):
                    row.pinned = 1 if action == "pin" else 0
                elif action in ("add_tag", "add_tags"):
                    tags = normalize_tags(parse_tags_json(row.tags) + normalize_tags(value))
                    row.tags = json.dumps(tags, ensure_ascii=False)
                elif action in ("remove_tag", "remove_tags"):
                    rm = set(normalize_tags(value))
                    tags = [t for t in parse_tags_json(row.tags) if t not in rm]
                    row.tags = json.dumps(tags, ensure_ascii=False)
                elif action == "set_browser":
                    row.browser = "chrome" if str(value) == "chrome" else "edge"
                elif action == "set_proxy_profile":
                    row.proxy_profile_id = str(value or "").strip()
                elif action == "set_ai_paused":
                    row.ai_paused = 1 if value else 0
                elif action == "set_ai_readonly":
                    row.ai_readonly = 1 if value else 0
                else:
                    raise ValidationError(f"不支持的批量操作：{action}")
                row.updated_at = now
                updated += 1
        return {"ok": True, "updated": updated}

    def rename_tag(self, old_tag: str, new_tag: str) -> int:
        old_clean, new_clean = (old_tag or "").strip(), (new_tag or "").strip()
        if not old_clean or not new_clean:
            raise ValidationError("原标签与新标签均不能为空")
        changed = 0
        with self.db.session() as sess:
            for row in sess.execute(select(Account)).scalars().all():
                tags = parse_tags_json(row.tags)
                if old_clean in tags:
                    replaced = normalize_tags([new_clean if t == old_clean else t for t in tags])
                    row.tags = json.dumps(replaced, ensure_ascii=False)
                    row.updated_at = time.time()
                    changed += 1
        return changed

    def delete_tag(self, tag: str) -> int:
        target = (tag or "").strip()
        if not target:
            raise ValidationError("标签不能为空")
        changed = 0
        with self.db.session() as sess:
            for row in sess.execute(select(Account)).scalars().all():
                tags = parse_tags_json(row.tags)
                if target in tags:
                    row.tags = json.dumps([t for t in tags if t != target], ensure_ascii=False)
                    row.updated_at = time.time()
                    changed += 1
        return changed

    def touch_launched(self, account_id: str, mode: str = "normal") -> None:
        now = time.time()
        with self.db.session() as sess:
            row = sess.get(Account, str(account_id))
            if row is not None:
                row.last_launched_at = now
                row.last_opened_at = now
                row.open_count = int(row.open_count or 0) + 1
            sess.add(RecentLaunch(account_id=str(account_id), opened_at=now, mode=mode))

    def get_recent_accounts(self, days: int = 2) -> dict[str, Any]:
        cutoff = time.time() - max(1, int(days)) * 86400
        with self.db.session() as sess:
            recent_rows = sess.execute(
                select(RecentLaunch.account_id, func.max(RecentLaunch.opened_at).label("last_at"))
                .where(RecentLaunch.opened_at >= cutoff)
                .group_by(RecentLaunch.account_id)
                .order_by(func.max(RecentLaunch.opened_at).desc())
            ).all()
            top_rows = sess.execute(
                select(Account).where(Account.open_count > 0).order_by(Account.open_count.desc()).limit(6)
            ).scalars().all()
            recent_items = []
            for acc_id, last_at in recent_rows:
                acc = sess.get(Account, acc_id)
                if acc is not None:
                    recent_items.append(
                        {"id": acc.id, "label": acc.label, "email": acc.email, "color": acc.color, "last_opened_at": float(last_at)}
                    )
            return {
                "recent": recent_items,
                "frequent": [
                    {"id": a.id, "label": a.label, "email": a.email, "color": a.color, "open_count": int(a.open_count or 0)}
                    for a in top_rows
                ],
            }

    # ── 代理预设 ────────────────────────────────────────────────────────────

    def list_proxy_profiles(self, *, include_raw_url: bool = False) -> list[dict[str, Any]]:
        with self.db.session() as sess:
            rows = sess.execute(select(ProxyProfile).order_by(ProxyProfile.created_at.asc())).scalars().all()
            return [self._proxy_dict(r, include_raw_url=include_raw_url) for r in rows]

    def get_proxy_profile(self, profile_id: str, *, include_raw_url: bool = False) -> dict[str, Any] | None:
        with self.db.session() as sess:
            row = sess.get(ProxyProfile, str(profile_id))
            return self._proxy_dict(row, include_raw_url=include_raw_url) if row is not None else None

    def save_proxy_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValidationError("代理预设名称不能为空")
        prof_id = str(data.get("id") or "").strip() or uuid.uuid4().hex[:10]
        raw_url = str(data.get("proxy_url") or "").strip()
        with self.db.session() as sess:
            existing = sess.get(ProxyProfile, prof_id)
            if existing is not None:
                existing.name = name
                if raw_url:
                    existing.proxy_url = self._safe_validate_proxy(raw_url)
                existing.note = str(data.get("note") or "").strip()
                sess.flush()
                return self._proxy_dict(existing)
            validated = self._safe_validate_proxy(raw_url)
            if not validated:
                raise ValidationError("代理地址不能为空")
            row = ProxyProfile(
                id=prof_id,
                name=name,
                proxy_url=validated,
                note=str(data.get("note") or "").strip(),
                created_at=time.time(),
            )
            sess.add(row)
            sess.flush()
            return self._proxy_dict(row)

    def delete_proxy_profile(self, profile_id: str) -> bool:
        with self.db.session() as sess:
            row = sess.get(ProxyProfile, str(profile_id))
            if row is None:
                return False
            sess.execute(
                update(Account).where(Account.proxy_profile_id == profile_id).values(proxy_profile_id="")
            )
            sess.delete(row)
            return True

    @staticmethod
    def _proxy_dict(row: ProxyProfile, *, include_raw_url: bool = False) -> dict[str, Any]:
        masked = redact_proxy_url(row.proxy_url)
        out: dict[str, Any] = {
            "id": row.id,
            "name": row.name,
            "proxy_url": row.proxy_url if include_raw_url else masked,
            "proxy_url_masked": masked,
            "has_auth": proxy_has_auth(row.proxy_url),
            "note": row.note or "",
            "created_at": float(row.created_at),
        }
        return out

    # ── 情景组（Workspace Sets） ────────────────────────────────────────────

    def list_workspace_sets(self) -> list[dict[str, Any]]:
        with self.db.session() as sess:
            rows = sess.execute(select(WorkspaceSet).order_by(WorkspaceSet.created_at.asc())).scalars().all()
            return [self._ws_dict(r) for r in rows]

    def get_workspace_set(self, set_id: str) -> dict[str, Any] | None:
        with self.db.session() as sess:
            row = sess.get(WorkspaceSet, str(set_id))
            return self._ws_dict(row) if row is not None else None

    def save_workspace_set(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValidationError("情景组名称不能为空")
        set_id = str(data.get("id") or "").strip() or uuid.uuid4().hex[:10]
        raw_ids = data.get("account_ids") or []
        ids = [str(i).strip() for i in raw_ids if str(i).strip()][:32]
        color = str(data.get("color") or "").strip()
        with self.db.session() as sess:
            row = sess.get(WorkspaceSet, set_id)
            if row is not None:
                row.name = name
                row.account_ids = json.dumps(ids, ensure_ascii=False)
                row.color = color
            else:
                row = WorkspaceSet(
                    id=set_id,
                    name=name,
                    account_ids=json.dumps(ids, ensure_ascii=False),
                    color=color,
                    created_at=time.time(),
                )
                sess.add(row)
            sess.flush()
            return self._ws_dict(row)

    def delete_workspace_set(self, set_id: str) -> bool:
        with self.db.session() as sess:
            row = sess.get(WorkspaceSet, str(set_id))
            if row is None:
                return False
            sess.delete(row)
            return True

    @staticmethod
    def _ws_dict(row: WorkspaceSet) -> dict[str, Any]:
        try:
            ids = json.loads(row.account_ids or "[]")
            if not isinstance(ids, list):
                ids = []
        except ValueError:
            ids = []
        return {
            "id": row.id,
            "name": row.name,
            "account_ids": [str(x) for x in ids],
            "color": row.color or "",
            "created_at": float(row.created_at),
        }

    # ── 脱敏清单导出/导入 ───────────────────────────────────────────────────

    def export_inventory(self) -> dict[str, Any]:
        """导出 100% 脱敏的窗口清单（不含密码、TOTP、代理凭据与 Cookie）。"""
        return {
            "format": "handoff-inventory-v1",
            "exported_at": time.time(),
            "accounts": [
                {
                    "label": a["label"],
                    "email": a["email"],
                    "browser": a["browser"],
                    "app_url": a["app_url"],
                    "color": a["color"],
                    "tags": a["tags"],
                    "notes": a["notes"],
                    "quick_urls": a["quick_urls"],
                    "ai_readonly": a["ai_readonly"],
                    "ai_paused": a["ai_paused"],
                    "ai_allowed_domains": a["ai_allowed_domains"],
                }
                for a in self.list_accounts()
            ],
            "workspace_sets": [
                {"name": ws["name"], "color": ws["color"]} for ws in self.list_workspace_sets()
            ],
        }

    def export_inventory_markdown(self) -> str:
        """导出 100% 脱敏的 Markdown 资产清单。"""
        accounts = self.list_accounts()
        lines = [
            "# Handoff 脱敏独立窗口资产清单",
            "",
            f"- 账号数量：{len(accounts)}",
            "",
            "| 名称 | 邮箱 | 浏览器 | 标签 | 代理（已脱敏） | AI 护栏 | 使用次数 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | ---: |",
        ]
        for a in accounts:
            tags = ", ".join(a.get("tags") or []) or "-"
            guards = []
            if a.get("ai_paused"):
                guards.append("暂停")
            if a.get("ai_readonly"):
                guards.append("只读")
            if a.get("ai_allowed_domains"):
                guards.append(f"白名单({a['ai_allowed_domains']})")
            guard_txt = " / ".join(guards) if guards else "正常"
            proxy_txt = a.get("proxy_url") or "默认/直连"
            cells = [
                str(a.get("label") or "").replace("|", "\\|"),
                str(a.get("email") or "-").replace("|", "\\|"),
                str(a.get("browser") or "edge"),
                tags.replace("|", "\\|"),
                str(proxy_txt).replace("|", "\\|"),
                guard_txt.replace("|", "\\|"),
                str(int(a.get("open_count") or 0)),
            ]
            lines.append("| " + " | ".join(cells) + " |")
        return "\n".join(lines) + "\n"

    def import_inventory(self, payload: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
        items = payload.get("accounts", []) if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise ValidationError("清单格式无效：缺少 accounts 数组")
        created = 0
        skipped = 0
        existing = {(a["label"].lower(), a["email"].lower()) for a in self.list_accounts()}
        for item in items:
            if not isinstance(item, dict):
                skipped += 1
                continue
            label = str(item.get("label") or "").strip()
            email = str(item.get("email") or "").strip()
            if not label or (label.lower(), email.lower()) in existing:
                skipped += 1
                continue
            self.create_account(
                {
                    "label": label,
                    "email": email,
                    "browser": item.get("browser", "edge"),
                    "app_url": item.get("app_url", "https://mail.google.com"),
                    "color": item.get("color", "#3b82f6"),
                    "tags": item.get("tags", []),
                    "notes": item.get("notes", ""),
                    "quick_urls": item.get("quick_urls", []),
                    "ai_readonly": bool(item.get("ai_readonly", False)),
                    "ai_paused": bool(item.get("ai_paused", False)),
                    "ai_allowed_domains": item.get("ai_allowed_domains", ""),
                }
            )
            existing.add((label.lower(), email.lower()))
            created += 1
        return {"ok": True, "created": created, "skipped": skipped}

    # ── 校验包装 ────────────────────────────────────────────────────────────

    @staticmethod
    def _safe_validate_proxy(raw: Any) -> str:
        try:
            return validate_proxy_url(raw)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    @staticmethod
    def _safe_normalize_quick_urls(raw: Any) -> list[dict[str, str]]:
        try:
            return normalize_quick_urls(raw)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    @staticmethod
    def _safe_normalize_domains(raw: Any) -> str:
        try:
            return normalize_allowed_domains(raw)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    @staticmethod
    def _safe_normalize_totp(raw: str) -> str:
        try:
            return normalize_totp_secret(raw)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
