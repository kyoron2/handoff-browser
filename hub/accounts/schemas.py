"""账号模块 Pydantic Schema：规范化标签、快捷链接、允许域名与敏感字段拦截。

严禁通过普通更新/MCP 通道读写 password / totp_secret / backup_codes / extra_keys。
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$")
_DOMAIN_RULE_RE = re.compile(
    r"^(?:localhost|127\.0\.0\.1|[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+)$"
)

SENSITIVE_ACCOUNT_FIELDS = frozenset(
    {
        "password",
        "password_enc",
        "totp_secret",
        "totp_secret_enc",
        "backup_codes",
        "backup_codes_enc",
        "extra_keys",
        "extra_keys_enc",
        "profile_dir",
    }
)


def normalize_tags(raw: Any) -> list[str]:
    """规范化账号标签：去空白、去空项、保序去重。"""
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [part for chunk in raw.replace("，", ",").split(",") for part in chunk.split()]
    elif isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        clean = item.strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def parse_tags_json(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return normalize_tags(raw)
    try:
        parsed = json.loads(str(raw))
        return normalize_tags(parsed) if isinstance(parsed, list) else []
    except ValueError:
        return []


def normalize_quick_urls(raw: Any) -> list[dict[str, str]]:
    """规范化单窗口常用直达链接（最多 6 条，仅允许 http/https）。"""
    if raw is None or raw == "":
        return []
    items = raw
    if isinstance(raw, str):
        try:
            items = json.loads(raw)
        except ValueError as exc:
            raise ValueError("quick_urls 必须是有效的 JSON 数组") from exc
    if not isinstance(items, (list, tuple)):
        raise ValueError("quick_urls 必须是数组")

    out: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for entry in items:
        if not isinstance(entry, dict):
            raise ValueError("quick_urls 的每一项必须是包含 label 和 url 的对象")
        url_str = str(entry.get("url") or "").strip()
        if not url_str:
            continue
        parsed = urlparse(url_str)
        if (parsed.scheme or "").lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"常用直达链接仅支持 http/https 网址：{url_str}")
        label_str = str(entry.get("label") or "").strip()
        if not label_str:
            host = (parsed.hostname or "").lower()
            label_str = host[4:] if host.startswith("www.") else (host or "快捷链接")
        key = url_str.lower()
        if key not in seen_urls:
            seen_urls.add(key)
            out.append({"label": label_str[:24], "url": url_str})
        if len(out) > 6:
            raise ValueError("每个独立窗口最多配置 6 个常用直达链接")
    return out


def parse_quick_urls_json(raw: Any) -> list[dict[str, str]]:
    if not raw:
        return []
    try:
        return normalize_quick_urls(raw)
    except ValueError:
        return []


def normalize_allowed_domains(raw: str | list[str] | tuple[str, ...] | None) -> str:
    """规范化 AI 域名白名单为小写逗号分隔字符串，禁止通配符 '*'。"""
    if raw is None:
        return ""
    if isinstance(raw, (list, tuple)):
        tokens = [str(x) for x in raw]
    elif isinstance(raw, str):
        tokens = [part for chunk in raw.replace("，", ",").replace("\n", ",").split(",") for part in chunk.split()]
    else:
        raise ValueError("ai_allowed_domains 必须是字符串或字符串列表")

    out: list[str] = []
    seen: set[str] = set()
    for item in tokens:
        s = item.strip().lower()
        if not s:
            continue
        if s in ("*", "*.*"):
            raise ValueError("域名白名单不允许使用通配符 '*'（留空即表示不限制）")
        if "://" in s:
            host = (urlparse(s).hostname or "").strip().lower()
        else:
            if s.startswith("*."):
                s = s[2:]
            host = s.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].split(":", 1)[0].strip().lower()
        host = host.rstrip(".")
        if not host or not _DOMAIN_RULE_RE.match(host):
            raise ValueError(f"无效的域名白名单规则：{item}")
        if host not in seen:
            seen.add(host)
            out.append(host)
    return ",".join(out)


def is_url_allowed_by_domains(url: str, allowed_domains_csv: str) -> tuple[bool, str]:
    """校验目标 URL 是否符合账号域名白名单（仅允许 http/https 与精确/子域匹配）。"""
    rules_csv = normalize_allowed_domains(allowed_domains_csv)
    if not rules_csv:
        return True, ""
    rules = [r for r in rules_csv.split(",") if r]
    parsed = urlparse((url or "").strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"{scheme or 'unknown'}://"
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "(empty-host)"
    for rule in rules:
        if host == rule or host.endswith("." + rule):
            return True, host
    return False, host


def reject_sensitive_fields(payload: dict[str, Any]) -> None:
    """拒绝任何通过 MCP 等非保险库通道访问或写入敏感凭据字段的请求。"""
    forbidden = sorted(k for k in payload.keys() if k in SENSITIVE_ACCOUNT_FIELDS)
    if forbidden:
        raise ValueError("敏感凭据字段不允许通过此接口访问或修改：" + ", ".join(forbidden))


class AccountCreateSchema(BaseModel):
    """创建账号请求体（允许可选保险库凭据）。"""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    label: str = ""
    email: str = ""
    tier: str = "cold"
    browser: str = "edge"
    proxy_url: str = ""
    proxy_profile_id: str = ""
    app_url: str = "https://mail.google.com"
    color: str = "#3b82f6"
    notes: str = ""
    password: str = ""
    totp_secret: str = ""
    backup_codes: str = ""
    extra_keys: str = ""
    pinned: bool = False
    tags: list[str] | str = Field(default_factory=list)
    ai_readonly: bool = False
    ai_paused: bool = False
    ai_allowed_domains: list[str] | str = ""
    quick_urls: list[dict[str, str]] | str = Field(default_factory=list)


class AccountUpdateSchema(BaseModel):
    """更新账号请求体（仅更新传入字段）。"""

    model_config = ConfigDict(extra="allow")

    label: str | None = None
    email: str | None = None
    tier: str | None = None
    browser: str | None = None
    proxy_url: str | None = None
    proxy_profile_id: str | None = None
    app_url: str | None = None
    color: str | None = None
    notes: str | None = None
    password: str | None = None
    totp_secret: str | None = None
    backup_codes: str | None = None
    extra_keys: str | None = None
    pinned: bool | None = None
    tags: list[str] | str | None = None
    ai_readonly: bool | None = None
    ai_paused: bool | None = None
    ai_allowed_domains: list[str] | str | None = None
    quick_urls: list[dict[str, str]] | str | None = None


class BatchUpdateSchema(BaseModel):
    """批量更新账号请求体。"""

    model_config = ConfigDict(extra="allow")

    account_ids: list[str] = Field(default_factory=list)
    action: str = ""
    value: Any = None
    tags: Any = None


class AccountCopySchema(BaseModel):
    """复制单个保险库字段到剪贴板请求体。"""

    model_config = ConfigDict(extra="ignore")

    field: str = "totp"


class ShortcutCreateSchema(BaseModel):
    """创建桌面快捷方式请求体。"""

    model_config = ConfigDict(extra="ignore")

    app_mode: bool = False


class ProxyProfileSchema(BaseModel):
    """代理预设创建/更新请求体。"""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    name: str
    proxy_url: str = ""
    note: str = ""


class WorkspaceSetSchema(BaseModel):
    """情景组创建/更新请求体。"""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    name: str
    account_ids: list[str] = Field(default_factory=list)
    color: str = ""


class TagRenameSchema(BaseModel):
    old_tag: str
    new_tag: str


class TagDeleteSchema(BaseModel):
    tag: str
