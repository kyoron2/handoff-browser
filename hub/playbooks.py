"""Per-account & per-site reusable Agent Playbooks (Markdown + front matter).

Playbooks live in ``data/playbooks/<site>/<slug>.md`` — strictly outside
``data/profiles/`` so browser cache cleanup never touches them.

Security model:
- Handoff NEVER executes scripts inside playbooks; playbooks are read-only
  guidance handed to AI agents, which still go through their own confirmation
  flow when calling ``browser_evaluate``.
- Playbooks written by an AI agent (``source="agent"``) are always saved as
  ``status="draft"`` and CANNOT overwrite user-authored or verified playbooks.
- Static risk scanner flags suspicious patterns (``document.cookie``, ``fetch``,
  ``XMLHttpRequest``, ``WebSocket``, ``eval``, external URLs in JS, etc.).
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any
from urllib.parse import urlparse

import hub.store as _store_mod

PLAYBOOKS_DIR = _store_mod.DATA_DIR / "playbooks"
MAX_PLAYBOOK_BYTES = 32 * 1024  # 32 KB hard limit per playbook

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


def normalize_site(site: str | None = None, url: str | None = None) -> str:
    """Normalize a site/domain into a safe directory name (e.g. 'douyin.com')."""
    raw = (site or "").strip().lower()
    if not raw and url:
        parsed = urlparse(url.strip())
        raw = (parsed.hostname or "").lower()
    if raw.startswith("http://") or raw.startswith("https://"):
        raw = (urlparse(raw).hostname or "").lower()
    if raw.startswith("www."):
        raw = raw[4:]
    cleaned = re.sub(r"[^a-z0-9.\-_]+", "-", raw).strip(".-")
    return cleaned or "general"


def slugify_name(name: str) -> str:
    """Create a filesystem-safe slug from a playbook name (supports CJK via short hash)."""
    raw = (name or "").strip()
    ascii_part = re.sub(r"[^a-zA-Z0-9\-_]+", "-", raw.lower()).strip("-_")
    if ascii_part and len(ascii_part) >= 3:
        return ascii_part[:48]
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    prefix = f"{ascii_part}-" if ascii_part else "pb-"
    return f"{prefix}{digest}"


def scan_playbook_risks(content: str, site: str = "general") -> list[str]:
    """Static risk check for suspicious JS/exfiltration patterns in a playbook."""
    text = content or ""
    warnings: list[str] = []
    for label, pattern in _RISK_PATTERNS:
        if pattern.search(text):
            warnings.append(label)

    # Check external domains referenced inside JS code fences
    norm_site = normalize_site(site)
    for match in _JS_FENCE_RE.finditer(text):
        js_body = match.group(1)
        for url_match in _URL_IN_JS_RE.finditer(js_body):
            host = normalize_site(url_match.group(1))
            if host and host not in ("127.0.0.1", "localhost") and (
                norm_site == "general" or (host != norm_site and not host.endswith("." + norm_site))
            ):
                msg = f"external domain in JS: {host}"
                if msg not in warnings:
                    warnings.append(msg)
    return warnings


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _serialize_playbook(meta: dict[str, Any], content: str) -> str:
    """Serialize metadata as JSON-compatible YAML front matter + Markdown body."""
    header_lines = ["---"]
    ordered_keys = [
        "name",
        "slug",
        "description",
        "site",
        "url",
        "scope",
        "account_ids",
        "source",
        "status",
        "updated_at",
        "verified_at",
    ]
    for key in ordered_keys:
        val = meta.get(key)
        header_lines.append(f"{key}: {json.dumps(val, ensure_ascii=False)}")
    header_lines.append("---")
    body = (content or "").strip()
    return "\n".join(header_lines) + "\n\n" + body + "\n"


def _parse_playbook_file(path: Path) -> dict[str, Any] | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except Exception:
        return None

    meta: dict[str, Any] = {}
    body = raw
    if raw.startswith("---"):
        lines = raw.splitlines()
        end_idx = -1
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end_idx = i
                break
        if end_idx > 0:
            for line in lines[1:end_idx]:
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                k = k.strip()
                v = v.strip()
                try:
                    meta[k] = json.loads(v)
                except Exception:
                    meta[k] = v.strip('"').strip("'")
            body = "\n".join(lines[end_idx + 1 :]).strip()

    site = normalize_site(str(meta.get("site") or path.parent.name))
    bucket = path.parent.name
    slug = str(meta.get("slug") or path.stem)
    name = str(meta.get("name") or slug)
    scope = str(meta.get("scope") or "account")
    if scope not in ("account", "all"):
        scope = "account"
    account_ids = meta.get("account_ids")
    if not isinstance(account_ids, list):
        account_ids = []
    account_ids = [str(a) for a in account_ids if str(a).strip()]
    source = str(meta.get("source") or "user")
    if source not in ("user", "agent"):
        source = "user"
    status = str(meta.get("status") or ("verified" if source == "user" else "draft"))
    if status not in ("draft", "verified"):
        status = "draft"

    warnings = scan_playbook_risks(body, site=site)
    return {
        "id": f"{bucket}/{slug}",
        "bucket": bucket,
        "site": site,
        "slug": slug,
        "name": name,
        "description": str(meta.get("description") or ""),
        "url": str(meta.get("url") or ""),
        "scope": scope,
        "account_ids": account_ids,
        "source": source,
        "status": status,
        "updated_at": str(meta.get("updated_at") or ""),
        "verified_at": str(meta.get("verified_at") or ""),
        "content": body,
        "warnings": warnings,
        "file_path": str(path),
    }


def _atomic_write_with_history(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        history_dir = path.parent / ".history"
        history_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        backup = history_dir / f"{path.stem}_{ts}.md"
        try:
            backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:
            pass
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class PlaybookStore:
    """File-backed store for account & site playbooks."""

    def __init__(self, root_dir: Path | None = None) -> None:
        self.root_dir = Path(root_dir) if root_dir is not None else (_store_mod.DATA_DIR / "playbooks")

    def switch_root_dir(self, new_root: Path) -> None:
        """Hot-switch this PlaybookStore instance to a different playbooks directory."""
        self.root_dir = Path(new_root)

    def _playbook_path(self, bucket: str, slug: str) -> Path:
        safe_bucket = re.sub(r"[^a-zA-Z0-9.\-_]+", "-", (bucket or "").strip()).strip(".-") or "general"
        safe_slug = re.sub(r"[^a-zA-Z0-9\-_]+", "-", (slug or "").strip()).strip("-_") or "playbook"
        return self.root_dir / safe_bucket / f"{safe_slug}.md"

    @staticmethod
    def _resolve_bucket(scope: str, site: str, account_id: str | None) -> str:
        if scope == "account" and account_id and str(account_id).strip():
            safe_acc = re.sub(r"[^a-zA-Z0-9\-_]+", "-", str(account_id).strip()).strip("-_")
            return f"acc_{safe_acc}"
        return f"site_{normalize_site(site)}"

    def list_all(self) -> list[dict[str, Any]]:
        if not self.root_dir.exists():
            return []
        items: list[dict[str, Any]] = []
        for site_dir in sorted(self.root_dir.iterdir()):
            if not site_dir.is_dir() or site_dir.name.startswith("."):
                continue
            for md_file in sorted(site_dir.glob("*.md")):
                pb = _parse_playbook_file(md_file)
                if pb is not None:
                    items.append(pb)
        items.sort(key=lambda x: (0 if x["status"] == "verified" else 1, x["site"], x["name"].lower()))
        return items

    def list_for_account(self, account_id: str, account_url: str = "") -> list[dict[str, Any]]:
        """Return playbooks bound to ``account_id`` OR site-wide (``scope='all'``)."""
        acc_id = str(account_id or "").strip()
        acc_site = normalize_site(url=account_url) if account_url else ""
        matched: list[dict[str, Any]] = []
        for pb in self.list_all():
            if acc_id and acc_id in pb["account_ids"]:
                matched.append(pb)
            elif pb["scope"] == "all":
                # Include site-wide playbooks if site is general, or matches account's default URL,
                # or has no restrictive site filter when listing for the account.
                if not acc_site or acc_site == "general" or pb["site"] in ("general", acc_site):
                    matched.append(pb)
                else:
                    # Also include site-wide playbooks so multi-site accounts can still see them
                    matched.append(pb)
        return matched

    def get(self, site: str, slug: str) -> dict[str, Any] | None:
        path = self._playbook_path(site, slug)
        if not path.exists():
            return None
        return _parse_playbook_file(path)

    def find_for_account(self, account_id: str, query: str, account_url: str = "") -> dict[str, Any] | None:
        q = (query or "").strip().lower()
        if not q:
            return None
        candidates = self.list_for_account(account_id, account_url=account_url)
        for pb in candidates:
            if q in (pb["id"].lower(), pb["slug"].lower(), pb["name"].lower()):
                return pb
        for pb in candidates:
            if q in pb["name"].lower() or q in pb["slug"].lower():
                return pb
        return None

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
    ) -> dict[str, Any]:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Playbook name is required")
        clean_content = (content or "").strip()
        if not clean_content:
            raise ValueError("Playbook content is required")
        if len(clean_content.encode("utf-8")) > MAX_PLAYBOOK_BYTES:
            raise ValueError(f"Playbook content exceeds {MAX_PLAYBOOK_BYTES // 1024} KB limit")

        norm_site = normalize_site(site=site, url=url)
        norm_scope = "all" if scope == "all" else "account"
        norm_source = "agent" if source == "agent" else "user"
        target_slug = slugify_name(slug or clean_name)
        bucket = self._resolve_bucket(norm_scope, norm_site, account_id)

        path = self._playbook_path(bucket, target_slug)
        existing = _parse_playbook_file(path) if path.exists() else None
        forked_from_protected = False

        # Security guard: AI agent cannot overwrite user-authored or verified playbooks.
        if norm_source == "agent" and existing is not None:
            if existing["source"] == "user" or existing["status"] == "verified":
                target_slug = f"{target_slug}-draft-{int(time.time()) % 100000}"
                path = self._playbook_path(bucket, target_slug)
                existing = None
                forked_from_protected = True

        account_ids: list[str] = []
        if norm_scope == "account" and account_id and str(account_id).strip():
            account_ids = [str(account_id).strip()]

        now = _iso_now()
        status = "draft" if norm_source == "agent" else "verified"
        verified_at = now if status == "verified" else ""

        meta = {
            "name": clean_name,
            "slug": target_slug,
            "description": (description or "").strip(),
            "site": norm_site,
            "url": (url or "").strip(),
            "scope": norm_scope,
            "account_ids": account_ids,
            "source": norm_source,
            "status": status,
            "updated_at": now,
            "verified_at": verified_at,
        }
        serialized = _serialize_playbook(meta, clean_content)
        _atomic_write_with_history(path, serialized)
        saved = _parse_playbook_file(path)
        assert saved is not None
        if forked_from_protected:
            saved["forked_as_draft"] = True
        return saved

    def verify(self, site: str, slug: str) -> dict[str, Any]:
        """Promote a draft playbook to verified (user-only action)."""
        path = self._playbook_path(site, slug)
        existing = _parse_playbook_file(path)
        if existing is None:
            raise ValueError("Playbook not found")
        now = _iso_now()
        meta = {
            "name": existing["name"],
            "slug": existing["slug"],
            "description": existing["description"],
            "site": existing["site"],
            "url": existing["url"],
            "scope": existing["scope"],
            "account_ids": existing["account_ids"],
            "source": existing["source"],
            "status": "verified",
            "updated_at": now,
            "verified_at": now,
        }
        _atomic_write_with_history(path, _serialize_playbook(meta, existing["content"]))
        updated = _parse_playbook_file(path)
        assert updated is not None
        return updated

    def delete(self, site: str, slug: str) -> bool:
        path = self._playbook_path(site, slug)
        if not path.exists():
            return False
        path.unlink()
        return True
