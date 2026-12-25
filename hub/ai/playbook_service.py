"""Playbooks 站点与账号操作手册服务（统一存入 SQLite playbooks 表）。

关键兼容保障：
1. ``id`` 严格保持 ``f"{site}/{slug}"``，兼容前端账号抽屉 ``pb.id.split('/')``；
2. 同时返回 ``risk_warnings`` 与 ``warnings`` 字段消除前后端分裂；
3. 启动期自动幂等导入历史 ``data/playbooks/**/*.md`` 文件并归档原目录；
4. 修复旧版站级筛选失效问题（严格按 ``site in ('general', acc_site)`` 过滤）。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select

from hub.ai.models import Playbook
from hub.core.database import Database
from hub.core.errors import NotFoundError, ValidationError

MAX_PLAYBOOK_BYTES = 32 * 1024

_RISK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("document.cookie access", re.compile(r"\bdocument\s*\.\s*cookie\b", re.I)),
    ("network fetch() call", re.compile(r"\bfetch\s*\(", re.I)),
    ("XMLHttpRequest usage", re.compile(r"\bXMLHttpRequest\b", re.I)),
    ("WebSocket usage", re.compile(r"\bWebSocket\b", re.I)),
    ("navigator.sendBeacon", re.compile(r"\bsendBeacon\s*\(", re.I)),
    ("eval() / Function() execution", re.compile(r"\b(eval\s*\(|new\s+Function\s*\()", re.I)),
    ("possible hardcoded secret/token", re.compile(r"(sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{30,})")),
]
_JS_FENCE_RE = re.compile(r"```(?:js|javascript|ts|typescript)\s*\n(.*?)```", re.I | re.S)
_URL_IN_JS_RE = re.compile(r"https?://([a-zA-Z0-9.-]+)", re.I)

BUILTIN_TEMPLATES: list[dict[str, str]] = [
    {
        "id": "gmail-check-unread",
        "name": "Gmail 检查未读邮件",
        "site": "mail.google.com",
        "description": "打开收件箱并汇总最新未读邮件发件人与主题",
        "content": "1. 打开 https://mail.google.com/mail/u/0/#inbox\n2. 使用 `browser_snapshot` 识别未读邮件行（含 `unread` 或加粗标题）\n3. 提取发件人、标题与时间并汇总给用户；未经确认严禁删除或回复。",
    },
    {
        "id": "github-notifications",
        "name": "GitHub 查看通知",
        "site": "github.com",
        "description": "读取未读 PR/Issue 通知并列出待处理项",
        "content": "1. 访问 https://github.com/notifications\n2. 截取页面快照并按仓库分组汇总未读通知标题与链接\n3. 不得擅自点击 Done 或修改仓库设置。",
    },
    {
        "id": "general-login-check",
        "name": "通用登录态核验",
        "site": "general",
        "description": "核验当前窗口目标站点是否仍保持登录",
        "content": "1. 打开目标站点首页并等待加载完成\n2. 通过页面快照检查头像/工作区标识或登录按钮\n3. 若跳转至登录页或出现验证码，立即调用 `request_login` 交由用户接力。",
    },
]


def normalize_site(site: str | None = None, url: str | None = None) -> str:
    """将域名或 URL 规范化为安全的站点标识符。"""
    raw = (site or "").strip().lower()
    if not raw and url:
        raw = (urlparse(url.strip()).hostname or "").lower()
    if raw.startswith(("http://", "https://")):
        raw = (urlparse(raw).hostname or "").lower()
    if raw.startswith("www."):
        raw = raw[4:]
    cleaned = re.sub(r"[^a-z0-9.\-_]+", "-", raw).strip(".-")
    return cleaned or "general"


def slugify_name(name: str) -> str:
    """生成稳定的 URL/ID 安全 slug（支持中文名称短哈希）。"""
    raw = (name or "").strip()
    ascii_part = re.sub(r"[^a-zA-Z0-9\-_]+", "-", raw.lower()).strip("-_")
    if ascii_part and len(ascii_part) >= 3:
        return ascii_part[:48]
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{ascii_part}-{digest}" if ascii_part else f"pb-{digest}"


def scan_playbook_risks(content: str, site: str = "general") -> list[str]:
    """静态扫描 Playbook 正文中的高风险 JS / 外传特征。"""
    text = content or ""
    warnings: list[str] = []
    for label, pattern in _RISK_PATTERNS:
        if pattern.search(text):
            warnings.append(label)
    norm_site = normalize_site(site)
    for match in _JS_FENCE_RE.finditer(text):
        for url_match in _URL_IN_JS_RE.finditer(match.group(1)):
            host = normalize_site(url_match.group(1))
            if host and host not in ("127.0.0.1", "localhost") and (
                norm_site == "general" or (host != norm_site and not host.endswith("." + norm_site))
            ):
                msg = f"external domain in JS: {host}"
                if msg not in warnings:
                    warnings.append(msg)
    return warnings


def _parse_legacy_md(path: Path) -> dict[str, Any] | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    meta: dict[str, Any] = {}
    body = raw
    if raw.startswith("---"):
        lines = raw.splitlines()
        end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), -1)
        if end_idx > 0:
            for line in lines[1:end_idx]:
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                v_s = v.strip()
                try:
                    meta[k.strip()] = json.loads(v_s)
                except ValueError:
                    meta[k.strip()] = v_s.strip('"').strip("'")
            body = "\n".join(lines[end_idx + 1 :]).strip()
    site = normalize_site(str(meta.get("site") or path.parent.name))
    slug = str(meta.get("slug") or path.stem)
    acc_ids = meta.get("account_ids") if isinstance(meta.get("account_ids"), list) else []
    return {
        "site": site,
        "slug": slug,
        "name": str(meta.get("name") or slug),
        "description": str(meta.get("description") or ""),
        "scope": "all" if str(meta.get("scope") or "account") == "all" else "account",
        "account_id": str(acc_ids[0]) if acc_ids else "",
        "source": "agent" if str(meta.get("source") or "user") == "agent" else "user",
        "status": "verified" if str(meta.get("status") or "draft") == "verified" else "draft",
        "content": body,
    }


class PlaybookService:
    """统一基于 SQLite 管理 Playbooks 增删改查、风险扫描与历史 .md 自动迁移。"""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.migrate_legacy_markdown()

    def migrate_legacy_markdown(self) -> int:
        """幂等导入历史 ``data/playbooks/**/*.md`` 至数据库，并将原目录归档为 ``playbooks.migrated``。"""
        legacy_dir = self.db.data_dir / "playbooks"
        if not legacy_dir.is_dir():
            return 0
        imported = 0
        for md_file in sorted(legacy_dir.rglob("*.md")):
            if ".history" in md_file.parts:
                continue
            parsed = _parse_legacy_md(md_file)
            if not parsed or not parsed["content"]:
                continue
            pb_id = f"{parsed['site']}/{parsed['slug']}"
            with self.db.session() as sess:
                if sess.get(Playbook, pb_id) is None:
                    now = time.time()
                    risks = scan_playbook_risks(parsed["content"], site=parsed["site"])
                    sess.add(
                        Playbook(
                            id=pb_id,
                            account_id=parsed["account_id"],
                            site=parsed["site"],
                            name=parsed["name"],
                            slug=parsed["slug"],
                            description=parsed["description"],
                            scope=parsed["scope"],
                            status=parsed["status"],
                            source=parsed["source"],
                            content=parsed["content"],
                            risk_flags_json=json.dumps(risks, ensure_ascii=False),
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    imported += 1
        archived = self.db.data_dir / "playbooks.migrated"
        if not archived.exists():
            try:
                legacy_dir.rename(archived)
            except OSError:
                return imported
        return imported

    def list_templates(self) -> list[dict[str, str]]:
        return list(BUILTIN_TEMPLATES)

    def list_all(self) -> list[dict[str, Any]]:
        with self.db.session() as sess:
            rows = sess.execute(select(Playbook)).scalars().all()
            items = [self._to_dict(r) for r in rows]
        items.sort(key=lambda x: (0 if x["status"] == "verified" else 1, x["site"], x["name"].lower()))
        return items

    def list_for_account(self, account_id: str, account_url: str = "") -> list[dict[str, Any]]:
        """返回绑定到该账号的手册，或严格匹配当前站点 / general 的全局手册。"""
        acc_id = str(account_id or "").strip()
        acc_site = normalize_site(url=account_url) if account_url else ""
        matched: list[dict[str, Any]] = []
        for pb in self.list_all():
            if acc_id and (pb["account_id"] == acc_id or acc_id in pb["account_ids"]):
                matched.append(pb)
            elif pb["scope"] == "all":
                if not acc_site or acc_site == "general" or pb["site"] in ("general", acc_site):
                    matched.append(pb)
        return matched

    def get(self, site: str, slug: str) -> dict[str, Any] | None:
        pb_id = f"{normalize_site(site)}/{slug.strip()}"
        with self.db.session() as sess:
            row = sess.get(Playbook, pb_id)
            if row is None:
                # 兼容旧路径或精确传入的未规范化 ID。
                row = sess.get(Playbook, f"{site}/{slug}")
            return self._to_dict(row) if row is not None else None

    def find_for_account(self, account_id: str, query: str, account_url: str = "") -> dict[str, Any] | None:
        q = (query or "").strip().lower()
        if not q:
            return None
        candidates = self.list_for_account(account_id, account_url=account_url)
        for pb in candidates:
            if q in (pb["id"].lower(), pb["slug"].lower(), pb["name"].lower()):
                return pb
        return next((pb for pb in candidates if q in pb["name"].lower() or q in pb["slug"].lower()), None)

    def save(
        self,
        *,
        name: str,
        description: str,
        content: str,
        account_id: str | None = None,
        site: str | None = None,
        url: str | None = None,
        scope: str = "account",
        source: str = "user",
        slug: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        clean_name = (name or "").strip()
        clean_content = (content or "").strip()
        if not clean_name:
            raise ValidationError("手册名称不能为空")
        if not clean_content:
            raise ValidationError("手册正文不能为空")
        if len(clean_content.encode("utf-8")) > MAX_PLAYBOOK_BYTES:
            raise ValidationError(f"手册正文超出 {MAX_PLAYBOOK_BYTES // 1024} KB 上限")

        norm_site = normalize_site(site=site, url=url)
        norm_scope = "all" if scope == "all" else "account"
        norm_source = "agent" if source == "agent" else "user"
        target_slug = slugify_name(slug or clean_name)
        pb_id = f"{norm_site}/{target_slug}"
        risks = scan_playbook_risks(clean_content, site=norm_site)
        now = time.time()
        forked = False

        with self.db.session() as sess:
            existing = sess.get(Playbook, pb_id)
            if norm_source == "agent" and existing is not None:
                if existing.source == "user" or existing.status == "verified":
                    target_slug = f"{target_slug}-draft-{int(now) % 100000}"
                    pb_id = f"{norm_site}/{target_slug}"
                    existing = None
                    forked = True
            target_status = "draft" if norm_source == "agent" else (status if status in ("draft", "verified") else "verified")
            acc_id = str(account_id or "").strip() if norm_scope == "account" else ""
            if existing is not None:
                existing.name = clean_name
                existing.description = (description or "").strip()
                existing.content = clean_content
                existing.scope = norm_scope
                existing.account_id = acc_id
                existing.status = target_status
                existing.source = norm_source
                existing.risk_flags_json = json.dumps(risks, ensure_ascii=False)
                existing.updated_at = now
                sess.flush()
                out = self._to_dict(existing)
            else:
                row = Playbook(
                    id=pb_id,
                    account_id=acc_id,
                    site=norm_site,
                    name=clean_name,
                    slug=target_slug,
                    description=(description or "").strip(),
                    scope=norm_scope,
                    status=target_status,
                    source=norm_source,
                    content=clean_content,
                    risk_flags_json=json.dumps(risks, ensure_ascii=False),
                    created_at=now,
                    updated_at=now,
                )
                sess.add(row)
                sess.flush()
                out = self._to_dict(row)
        if forked:
            out["forked_as_draft"] = True
        return out

    def verify(self, site: str, slug: str) -> dict[str, Any]:
        pb_id = f"{normalize_site(site)}/{slug.strip()}"
        with self.db.session() as sess:
            row = sess.get(Playbook, pb_id) or sess.get(Playbook, f"{site}/{slug}")
            if row is None:
                raise NotFoundError("手册不存在")
            row.status = "verified"
            row.updated_at = time.time()
            sess.flush()
            return self._to_dict(row)

    def delete(self, site: str, slug: str) -> bool:
        pb_id = f"{normalize_site(site)}/{slug.strip()}"
        with self.db.session() as sess:
            row = sess.get(Playbook, pb_id) or sess.get(Playbook, f"{site}/{slug}")
            if row is None:
                return False
            sess.delete(row)
            return True

    def rebind_account_ids(self, id_map: dict[str, str]) -> int:
        """备份跨机导入时按 ``old_id -> new_id`` 映射修复账号级 Playbook 绑定。"""
        if not id_map:
            return 0
        updated = 0
        with self.db.session() as sess:
            for row in sess.execute(select(Playbook)).scalars().all():
                if row.account_id in id_map:
                    row.account_id = id_map[row.account_id]
                    updated += 1
        return updated

    @staticmethod
    def _to_dict(row: Playbook) -> dict[str, Any]:
        try:
            risks = json.loads(row.risk_flags_json or "[]")
            if not isinstance(risks, list):
                risks = []
        except ValueError:
            risks = []
        return {
            "id": row.id,
            "site": row.site,
            "slug": row.slug,
            "name": row.name,
            "description": row.description,
            "scope": row.scope,
            "account_id": row.account_id or "",
            "account_ids": [row.account_id] if row.account_id else [],
            "source": row.source,
            "status": row.status,
            "content": row.content,
            # 同时提供 risk_warnings 与 warnings，消除全局抽屉与账号抽屉字段分裂。
            "risk_warnings": risks,
            "warnings": risks,
            "created_at": float(row.created_at),
            "updated_at": float(row.updated_at),
        }
