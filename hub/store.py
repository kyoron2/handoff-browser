"""SQLite + Windows DPAPI encrypted vault for Google accounts, secrets, and settings."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse

from hub.dpapi import (
    decrypt_portable_bundle,
    dpapi_decrypt,
    dpapi_encrypt,
    encrypt_portable_bundle,
)
from hub.proxy import proxy_has_auth, redact_proxy_url, validate_proxy_url
from hub.totp import generate_totp, normalize_totp_secret


def resolve_app_dirs(
    frozen: bool | None = None,
    executable: str | None = None,
    meipass: str | None = None,
) -> tuple[Path, Path]:
    """Return (BASE_DIR, RESOURCE_DIR) for both source and PyInstaller frozen runs.

    - BASE_DIR: writable app root where ``data/`` lives (next to Handoff.exe when frozen).
    - RESOURCE_DIR: read-only bundled assets root (``sys._MEIPASS`` when frozen, repo root in source).
    """
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if is_frozen:
        exe_path = Path(executable if executable is not None else sys.executable).resolve()
        base_dir = exe_path.parent
        mp = meipass if meipass is not None else getattr(sys, "_MEIPASS", None)
        resource_dir = Path(mp).resolve() if mp else base_dir
        return base_dir, resource_dir
    root = Path(__file__).resolve().parent.parent
    return root, root


def user_config_path() -> Path:
    """Return the per-user Handoff config path that survives portable exe upgrades."""
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            return Path(local_app) / "Handoff" / "config.json"
        return Path.home() / ".handoff" / "config.json"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / "handoff" / "config.json"
    return Path.home() / ".config" / "handoff" / "config.json"


def read_user_config(config_path: Path | None = None) -> dict[str, Any]:
    """Read the per-user JSON config file (returns {} if missing or invalid)."""
    cfg_file = config_path if config_path is not None else user_config_path()
    try:
        if not cfg_file.is_file():
            return {}
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_user_config(data: dict[str, Any], config_path: Path | None = None) -> Path:
    """Atomically persist the per-user JSON config file."""
    cfg_file = config_path if config_path is not None else user_config_path()
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = cfg_file.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_file, cfg_file)
    return cfg_file


def default_user_data_dir() -> Path:
    """Return the OS-standard per-user data directory that persists across upgrades."""
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            return Path(local_app) / "Handoff" / "data"
        return Path.home() / ".handoff" / "data"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Handoff" / "data"
    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg_data:
        return Path(xdg_data) / "handoff" / "data"
    return Path.home() / ".local" / "share" / "handoff" / "data"


def _is_installed_package_dir(base_dir: Path) -> bool:
    """Return True when ``base_dir`` points into Python ``site-packages`` or ``dist-packages``."""
    return any(part.lower() in ("site-packages", "dist-packages") for part in base_dir.parts)


def default_data_dir_for_base(base_dir: Path, frozen: bool | None = None) -> Path:
    """Return the default data directory when no env var or custom config is set.

    - In frozen builds: uses ``<base_dir>/data`` if ``portable.flag`` or an existing
      ``<base_dir>/data/vault.db`` is present (seamless legacy portable compatibility);
      otherwise defaults to OS-standard ``%LOCALAPPDATA%\\Handoff\\data`` so upgrades
      always inherit user data automatically.
    - In wheel / ``uv tool`` installs (``site-packages`` / ``dist-packages``): always
      uses OS-standard per-user data directory so tool upgrades never wipe user vaults.
    - In source runs: uses ``<base_dir>/data``.
    """
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    local_data = base_dir / "data"
    if not is_frozen:
        if _is_installed_package_dir(base_dir):
            return default_user_data_dir()
        return local_data
    if (base_dir / "portable.flag").exists() or (local_data / "vault.db").is_file():
        return local_data
    return default_user_data_dir()


def resolve_data_dir(
    base_dir: Path,
    env_value: str | None = None,
    config_path: Path | None = None,
    frozen: bool | None = None,
) -> Path:
    """Return the writable data directory.

    Priority:
      1. ``HANDOFF_DATA_DIR`` environment variable (e.g. isolated tests / CLI override)
      2. Per-user config file (``%LOCALAPPDATA%\\Handoff\\config.json`` -> ``data_dir``)
      3. Legacy portable ``<base_dir>/data`` (if ``portable.flag`` or ``vault.db`` exists)
      4. OS-standard per-user data dir (``%LOCALAPPDATA%\\Handoff\\data``) when frozen,
         or ``<base_dir>/data`` when running from source
    """
    raw = os.environ.get("HANDOFF_DATA_DIR", "") if env_value is None else env_value
    raw = (raw or "").strip()
    if raw:
        return Path(os.path.expandvars(raw)).expanduser().resolve()
    cfg_dir = str(read_user_config(config_path).get("data_dir") or "").strip()
    if cfg_dir:
        return Path(os.path.expandvars(cfg_dir)).expanduser().resolve()
    return default_data_dir_for_base(base_dir, frozen=frozen).resolve()


BASE_DIR, RESOURCE_DIR = resolve_app_dirs()
DATA_DIR = resolve_data_dir(BASE_DIR)
PROFILES_DIR = DATA_DIR / "profiles"
DB_PATH = DATA_DIR / "vault.db"


def set_configured_data_dir(
    new_dir: str | None,
    *,
    config_path: Path | None = None,
    base_dir: Path | None = None,
    frozen: bool | None = None,
    update_globals: bool = True,
) -> Path:
    """Persist a custom data directory (or reset to default when empty) and update active paths."""
    global DATA_DIR, PROFILES_DIR, DB_PATH

    root_base = base_dir if base_dir is not None else BASE_DIR
    cleaned = (new_dir or "").strip()
    if cleaned:
        target = Path(os.path.expandvars(cleaned)).expanduser().resolve()
        if target.exists() and not target.is_dir():
            raise ValueError(f"目标路径不是文件夹：{target}")
        target.mkdir(parents=True, exist_ok=True)
        # Verify directory is writable
        probe = target / f".handoff_write_test_{uuid.uuid4().hex[:8]}"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            raise ValueError(f"目录不可写：{target}（{exc}）") from exc
        cfg = read_user_config(config_path)
        cfg["data_dir"] = str(target)
        write_user_config(cfg, config_path)
    else:
        target = default_data_dir_for_base(root_base, frozen=frozen).resolve()
        target.mkdir(parents=True, exist_ok=True)
        cfg = read_user_config(config_path)
        cfg.pop("data_dir", None)
        write_user_config(cfg, config_path)

    if update_globals:
        DATA_DIR = target
        PROFILES_DIR = target / "profiles"
        DB_PATH = target / "vault.db"
        PROFILES_DIR.mkdir(parents=True, exist_ok=True)
        launcher_mod = sys.modules.get("hub.launcher")
        if launcher_mod is not None:
            setattr(launcher_mod, "PROFILES_DIR", PROFILES_DIR)
        playbooks_mod = sys.modules.get("hub.playbooks")
        if playbooks_mod is not None:
            setattr(playbooks_mod, "PLAYBOOKS_DIR", DATA_DIR / "playbooks")
    return target

DEFAULT_SETTINGS = {
    "flclash_host": "",
    "flclash_port": "",
    "flclash_node_name": "美国-01",
    "flclash_group_name": "Google-固定节点",
    "default_browser": "edge",
    "clipboard_clear_sec": "30",
    "max_hot_warning": "2",
    "max_active_windows": "0",
    "router_fallback_browser": "edge",
    "router_patterns": "accounts.google.com/o/oauth2\naccounts.google.com/v3/signin\naccounts.google.com/ServiceLogin",
    "sync_folder": "",
    "sync_auto": "0",
    "sync_passphrase_enc": "",
    "sync_last_at": "0",
}

# Settings bound to this PC / OS user: never exported into portable bundles and never
# overwritten by an imported bundle (e.g. the DPAPI-encrypted sync passphrase).
MACHINE_BOUND_SETTINGS = frozenset({"sync_passphrase_enc", "sync_folder", "sync_last_at"})

# Internal settings that must only be written through dedicated code paths (configure_sync / sync_*),
# never through the generic settings API.
INTERNAL_SETTINGS = frozenset({"sync_passphrase_enc", "sync_last_at"})


def _parse_int_setting(key: str, value: Any, minimum: int, maximum: int | None = None) -> str:
    raw = str(value if value is not None else "").strip()
    if raw == "":
        return DEFAULT_SETTINGS[key]
    try:
        num = int(raw)
    except ValueError as exc:
        raise ValueError(f"设置项 {key} 必须是整数") from exc
    if num < minimum or (maximum is not None and num > maximum):
        bound = f"{minimum}-{maximum}" if maximum is not None else f">= {minimum}"
        raise ValueError(f"设置项 {key} 超出允许范围（{bound}）")
    return str(num)


def normalize_setting_value(key: str, value: Any) -> str:
    """Validate and normalize a single setting value. Raises ValueError for invalid input."""
    if key == "flclash_port":
        return _parse_int_setting(key, value, 1, 65535)
    if key == "clipboard_clear_sec":
        return _parse_int_setting(key, value, 0)
    return str(value if value is not None else "").strip()


def _normalize_tags(raw: Any) -> list[str]:
    """Normalize account tags: strip whitespace, drop empties, preserve order while deduplicating."""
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


def _parse_tags_json(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return _normalize_tags(raw)
    try:
        parsed = json.loads(str(raw))
        return _normalize_tags(parsed) if isinstance(parsed, list) else []
    except Exception:
        return []


def normalize_quick_urls(raw: Any) -> list[dict[str, str]]:
    """Normalize per-account Quick Launch URLs (max 6, strictly http/https only)."""
    if raw is None or raw == "":
        return []
    items = raw
    if isinstance(raw, str):
        try:
            items = json.loads(raw)
        except Exception as exc:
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
        label_str = label_str[:24]
        key = url_str.lower()
        if key not in seen_urls:
            seen_urls.add(key)
            out.append({"label": label_str, "url": url_str})
        if len(out) > 6:
            raise ValueError("每个独立窗口最多配置 6 个常用直达链接")
    return out


def _parse_quick_urls_json(raw: Any) -> list[dict[str, str]]:
    if not raw:
        return []
    try:
        return normalize_quick_urls(raw)
    except Exception:
        return []


_DOMAIN_RULE_RE = re.compile(
    r"^(?:localhost|127\.0\.0\.1|[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+)$"
)


def normalize_allowed_domains(raw: str | list[str] | tuple[str, ...] | None) -> str:
    """Normalize per-account AI allowed domain list into canonical comma-separated lowercase domains."""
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
            parsed = urlparse(s)
            host = (parsed.hostname or "").strip().lower()
        else:
            # Strip leading wildcard "*.", path, query, fragment, and port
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
    """Validate whether a navigation URL is permitted by an account's domain allowlist.

    Returns ``(True, host)`` if allowed, or ``(False, rejected_target)`` if blocked.
    Strictly permits only http/https schemes and enforces exact or subdomain suffix matching
    (so ``github.com`` permits ``docs.github.com`` but blocks ``evilgithub.com``).
    """
    rules_csv = normalize_allowed_domains(allowed_domains_csv)
    if not rules_csv:
        return True, ""
    rules = [r for r in rules_csv.split(",") if r]

    raw_url = (url or "").strip()
    parsed = urlparse(raw_url)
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


class VaultStore:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path if db_path is not None else DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        (self.db_path.parent / "profiles").mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def switch_db_path(self, new_db_path: Path) -> None:
        """Hot-switch this VaultStore instance to a different vault.db path."""
        with self._lock:
            self.db_path = new_db_path
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            (self.db_path.parent / "profiles").mkdir(parents=True, exist_ok=True)
            self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=15000")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    email TEXT NOT NULL,
                    tier TEXT NOT NULL DEFAULT 'cold',
                    browser TEXT NOT NULL DEFAULT 'edge',
                    proxy_url TEXT NOT NULL DEFAULT '',
                    app_url TEXT NOT NULL DEFAULT 'https://mail.google.com',
                    color TEXT NOT NULL DEFAULT '#3b82f6',
                    notes TEXT NOT NULL DEFAULT '',
                    password_enc TEXT NOT NULL DEFAULT '',
                    totp_secret_enc TEXT NOT NULL DEFAULT '',
                    backup_codes_enc TEXT NOT NULL DEFAULT '',
                    extra_keys_enc TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    tags TEXT NOT NULL DEFAULT '[]',
                    ai_readonly INTEGER NOT NULL DEFAULT 0,
                    ai_paused INTEGER NOT NULL DEFAULT 0,
                    ai_allowed_domains TEXT NOT NULL DEFAULT '',
                    quick_urls TEXT NOT NULL DEFAULT '[]',
                    last_launched_at REAL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            # Safe schema migration for existing vault.db files lacking pinned / tags / ai_guard columns
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)").fetchall()}
            if "pinned" not in cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
            if "tags" not in cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")
            if "ai_readonly" not in cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN ai_readonly INTEGER NOT NULL DEFAULT 0")
            if "ai_paused" not in cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN ai_paused INTEGER NOT NULL DEFAULT 0")
            if "ai_allowed_domains" not in cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN ai_allowed_domains TEXT NOT NULL DEFAULT ''")
            if "quick_urls" not in cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN quick_urls TEXT NOT NULL DEFAULT '[]'")
            if "proxy_profile_id" not in cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN proxy_profile_id TEXT NOT NULL DEFAULT ''")
            if "last_opened_at" not in cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN last_opened_at REAL NOT NULL DEFAULT 0")
            if "open_count" not in cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN open_count INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS proxy_profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    proxy_url TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS recent_launches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL,
                    opened_at REAL NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'normal'
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_recent_launches_at ON recent_launches(opened_at DESC, id DESC)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workspace_sets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    account_ids TEXT NOT NULL DEFAULT '[]',
                    color TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    account_id TEXT NOT NULL,
                    account_label TEXT NOT NULL DEFAULT '',
                    tool_name TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    duration_ms REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_log_ts ON audit_log(ts DESC, id DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_log_account ON audit_log(account_id, id DESC)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_leases (
                    account_id TEXT PRIMARY KEY,
                    holder_id TEXT NOT NULL,
                    holder_label TEXT NOT NULL DEFAULT '',
                    tool_name TEXT NOT NULL DEFAULT '',
                    acquired_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            for k, v in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (k, v),
                )
            conn.commit()

    # ── Settings ─────────────────────────────────────────────────────────────

    def get_settings(self) -> dict[str, str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            out = dict(DEFAULT_SETTINGS)
            for r in rows:
                out[r["key"]] = r["value"]
            return out

    def update_settings(self, updates: dict[str, Any]) -> dict[str, str]:
        if not isinstance(updates, dict):
            raise ValueError("设置数据格式无效")
        # Validate everything first so an invalid value never leaves a half-applied update.
        normalized = {k: normalize_setting_value(k, v) for k, v in updates.items() if k in DEFAULT_SETTINGS}
        with self._lock, self._connect() as conn:
            for k, v in normalized.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, v),
                )
            conn.commit()
        return self.get_settings()

    def update_public_settings(self, updates: dict[str, Any]) -> dict[str, str]:
        """Update settings from an untrusted API caller: internal keys are silently ignored."""
        if not isinstance(updates, dict):
            raise ValueError("设置数据格式无效")
        return self.update_settings({k: v for k, v in updates.items() if k not in INTERNAL_SETTINGS})

    # ── Accounts ─────────────────────────────────────────────────────────────

    def _row_to_public(self, row: sqlite3.Row) -> dict[str, Any]:
        has_totp = bool(row["totp_secret_enc"])
        totp_preview = None
        if has_totp:
            try:
                sec = dpapi_decrypt(row["totp_secret_enc"])
                totp_preview = generate_totp(sec)
            except Exception:
                totp_preview = {"code": "ERR", "remaining": 0, "period": 30}

        return {
            "id": row["id"],
            "label": row["label"],
            "email": row["email"],
            "tier": row["tier"],
            "browser": row["browser"],
            "proxy_url": row["proxy_url"],
            "proxy_profile_id": str(row["proxy_profile_id"] or "") if "proxy_profile_id" in row.keys() else "",
            "app_url": row["app_url"],
            "color": row["color"],
            "notes": row["notes"],
            "pinned": bool(row["pinned"]) if "pinned" in row.keys() else False,
            "tags": _parse_tags_json(row["tags"]) if "tags" in row.keys() else [],
            "ai_readonly": bool(row["ai_readonly"]) if "ai_readonly" in row.keys() else False,
            "ai_paused": bool(row["ai_paused"]) if "ai_paused" in row.keys() else False,
            "ai_allowed_domains": str(row["ai_allowed_domains"] or "") if "ai_allowed_domains" in row.keys() else "",
            "ai_allowed_domains_list": [
                d for d in (str(row["ai_allowed_domains"] or "").split(",") if "ai_allowed_domains" in row.keys() else []) if d
            ],
            "quick_urls": _parse_quick_urls_json(row["quick_urls"]) if "quick_urls" in row.keys() else [],
            "has_password": bool(row["password_enc"]),
            "has_totp": has_totp,
            "totp": totp_preview,
            "has_backup_codes": bool(row["backup_codes_enc"]),
            "has_extra_keys": bool(row["extra_keys_enc"]),
            "last_launched_at": row["last_launched_at"] or 0,
            "last_opened_at": (
                float(row["last_opened_at"] or 0)
                if "last_opened_at" in row.keys() and float(row["last_opened_at"] or 0) > 0
                else float(row["last_launched_at"] or 0)
            ),
            "open_count": int(row["open_count"] or 0) if "open_count" in row.keys() else 0,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "profile_dir": str(self.db_path.parent / "profiles" / row["id"]),
        }

    def list_accounts(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM accounts ORDER BY pinned DESC, created_at ASC"
            ).fetchall()
            return [self._row_to_public(r) for r in rows]

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            return self._row_to_public(row) if row else None

    def get_account_secrets(self, account_id: str) -> dict[str, str]:
        """Decrypt and return sensitive fields for a specific account."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                raise KeyError("账号不存在")
            return {
                "email": row["email"],
                "password": dpapi_decrypt(row["password_enc"]) if row["password_enc"] else "",
                "totp_secret": dpapi_decrypt(row["totp_secret_enc"]) if row["totp_secret_enc"] else "",
                "backup_codes": dpapi_decrypt(row["backup_codes_enc"]) if row["backup_codes_enc"] else "",
                "extra_keys": dpapi_decrypt(row["extra_keys_enc"]) if row["extra_keys_enc"] else "",
            }

    def create_account(self, data: dict[str, Any]) -> dict[str, Any]:
        label = (data.get("label") or "").strip()
        email = (data.get("email") or "").strip()
        if not email and not label:
            raise ValueError("邮箱或显示名称至少填写一项")
        if not label:
            label = email.split("@")[0]

        totp_raw = (data.get("totp_secret") or "").strip()
        totp_norm = normalize_totp_secret(totp_raw) if totp_raw else ""

        now = time.time()
        raw_id = (data.get("id") or "").strip()
        acc_id = raw_id if (raw_id and raw_id.isalnum() and len(raw_id) <= 24) else uuid.uuid4().hex[:12]
        tier = "hot" if data.get("tier") == "hot" else "cold"
        browser = "chrome" if data.get("browser") == "chrome" else "edge"
        proxy_url = validate_proxy_url(data.get("proxy_url"))
        proxy_profile_id = str(data.get("proxy_profile_id") or "").strip()[:32]
        app_url = (data.get("app_url") or "https://mail.google.com").strip() or "https://mail.google.com"
        color = (data.get("color") or "#3b82f6").strip()
        notes = (data.get("notes") or "").strip()
        pinned = 1 if bool(data.get("pinned", False)) else 0
        tags_json = json.dumps(_normalize_tags(data.get("tags")), ensure_ascii=False)
        quick_urls_json = json.dumps(normalize_quick_urls(data.get("quick_urls")), ensure_ascii=False)

        password_enc = dpapi_encrypt(data.get("password") or "")
        totp_enc = dpapi_encrypt(totp_norm)
        backup_enc = dpapi_encrypt((data.get("backup_codes") or "").strip())
        extra_enc = dpapi_encrypt((data.get("extra_keys") or "").strip())

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO accounts (
                    id, label, email, tier, browser, proxy_url, proxy_profile_id, app_url, color, notes,
                    password_enc, totp_secret_enc, backup_codes_enc, extra_keys_enc,
                    pinned, tags, quick_urls, last_launched_at, last_opened_at, open_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?)
                """,
                (
                    acc_id, label, email, tier, browser, proxy_url, proxy_profile_id, app_url, color, notes,
                    password_enc, totp_enc, backup_enc, extra_enc, pinned, tags_json, quick_urls_json, now, now,
                ),
            )
            conn.commit()
        (self.db_path.parent / "profiles" / acc_id).mkdir(parents=True, exist_ok=True)
        return self.get_account(acc_id)  # type: ignore[return-value]

    def duplicate_account(self, account_id: str) -> dict[str, Any]:
        """Clone ONLY non-sensitive metadata into a fresh isolated window.

        NEVER copies email, password, TOTP secret, backup/extra keys, cookies,
        or any files from the source browser profile directory.
        """
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                raise KeyError("账号不存在")
            cols = set(row.keys())
            base_label = str(row["label"] or "").strip() or "未命名窗口"
            clone_payload: dict[str, Any] = {
                "label": f"{base_label} (副本)",
                "email": "",
                "tier": "hot" if row["tier"] == "hot" else "cold",
                "browser": "chrome" if row["browser"] == "chrome" else "edge",
                "proxy_url": str(row["proxy_url"] or "").strip(),
                "proxy_profile_id": str(row["proxy_profile_id"] or "").strip() if "proxy_profile_id" in cols else "",
                "app_url": str(row["app_url"] or "https://mail.google.com").strip() or "https://mail.google.com",
                "color": str(row["color"] or "#3b82f6").strip(),
                "notes": str(row["notes"] or "").strip(),
                "pinned": False,
                "tags": _parse_tags_json(row["tags"]) if "tags" in cols else [],
                "quick_urls": _parse_quick_urls_json(row["quick_urls"]) if "quick_urls" in cols else [],
                "password": "",
                "totp_secret": "",
                "backup_codes": "",
                "extra_keys": "",
            }
            ai_readonly = bool(row["ai_readonly"]) if "ai_readonly" in cols else False
            ai_allowed_domains = str(row["ai_allowed_domains"] or "") if "ai_allowed_domains" in cols else ""

        created = self.create_account(clone_payload)
        if ai_readonly or ai_allowed_domains:
            created = self.set_ai_guard(
                created["id"],
                ai_readonly=ai_readonly,
                ai_allowed_domains=ai_allowed_domains,
            )
        return created

    def update_account(self, account_id: str, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                raise KeyError("账号不存在")

            label = (data.get("label") if "label" in data else row["label"]).strip()
            email = (data.get("email") if "email" in data else row["email"]).strip()
            if not email and not label:
                raise ValueError("邮箱或显示名称至少填写一项")
            if not label:
                label = email.split("@")[0]

            tier = data.get("tier", row["tier"])
            tier = "hot" if tier == "hot" else "cold"
            browser = data.get("browser", row["browser"])
            browser = "chrome" if browser == "chrome" else "edge"
            if "proxy_url" in data:
                raw_incoming = (data.get("proxy_url") or "").strip()
                existing_proxy = str(row["proxy_url"] or "")
                if raw_incoming and "***@" in raw_incoming and raw_incoming == redact_proxy_url(existing_proxy):
                    proxy_url = existing_proxy
                else:
                    proxy_url = validate_proxy_url(raw_incoming)
            else:
                proxy_url = str(row["proxy_url"] or "").strip()
            if "proxy_profile_id" in data:
                proxy_profile_id = str(data.get("proxy_profile_id") or "").strip()[:32]
            else:
                proxy_profile_id = str(row["proxy_profile_id"] or "") if "proxy_profile_id" in row.keys() else ""
            app_url = (data.get("app_url") if "app_url" in data else row["app_url"]).strip() or "https://mail.google.com"
            color = (data.get("color") if "color" in data else row["color"]).strip()
            notes = (data.get("notes") if "notes" in data else row["notes"]).strip()
            pinned = (1 if bool(data.get("pinned")) else 0) if "pinned" in data else int(row["pinned"] or 0)
            tags_json = (
                json.dumps(_normalize_tags(data.get("tags")), ensure_ascii=False)
                if "tags" in data
                else (row["tags"] or "[]")
            )
            quick_urls_json = (
                json.dumps(normalize_quick_urls(data.get("quick_urls")), ensure_ascii=False)
                if "quick_urls" in data
                else (row["quick_urls"] if "quick_urls" in row.keys() and row["quick_urls"] else "[]")
            )

            # For secret fields: only overwrite when explicitly provided (non-None)
            password_enc = row["password_enc"]
            if data.get("password") is not None:
                password_enc = dpapi_encrypt(data["password"])

            totp_enc = row["totp_secret_enc"]
            if data.get("totp_secret") is not None:
                raw_t = data["totp_secret"].strip()
                totp_enc = dpapi_encrypt(normalize_totp_secret(raw_t)) if raw_t else ""

            backup_enc = row["backup_codes_enc"]
            if data.get("backup_codes") is not None:
                backup_enc = dpapi_encrypt(data["backup_codes"].strip())

            extra_enc = row["extra_keys_enc"]
            if data.get("extra_keys") is not None:
                extra_enc = dpapi_encrypt(data["extra_keys"].strip())

            conn.execute(
                """
                UPDATE accounts SET
                    label=?, email=?, tier=?, browser=?, proxy_url=?, proxy_profile_id=?, app_url=?, color=?, notes=?,
                    password_enc=?, totp_secret_enc=?, backup_codes_enc=?, extra_keys_enc=?,
                    pinned=?, tags=?, quick_urls=?, updated_at=?
                WHERE id=?
                """,
                (
                    label, email, tier, browser, proxy_url, proxy_profile_id, app_url, color, notes,
                    password_enc, totp_enc, backup_enc, extra_enc, pinned, tags_json, quick_urls_json, time.time(), account_id,
                ),
            )
            conn.commit()
        return self.get_account(account_id)  # type: ignore[return-value]

    def toggle_pin(self, account_id: str, pinned: bool | None = None) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT pinned FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                raise KeyError("账号不存在")
            new_val = (0 if row["pinned"] else 1) if pinned is None else (1 if pinned else 0)
            conn.execute(
                "UPDATE accounts SET pinned = ?, updated_at = ? WHERE id = ?",
                (new_val, time.time(), account_id),
            )
            conn.commit()
        return self.get_account(account_id)  # type: ignore[return-value]

    # ── AI Guard & Local Operation Audit Feed (v2.0) ─────────────────────────

    def set_ai_guard(
        self,
        account_id: str,
        *,
        ai_readonly: bool | None = None,
        ai_paused: bool | None = None,
        ai_allowed_domains: str | list[str] | None = None,
    ) -> dict[str, Any]:
        """Toggle or explicitly set per-account AI read-only guard, pause state, and domain allowlist."""
        norm_domains = (
            normalize_allowed_domains(ai_allowed_domains)
            if ai_allowed_domains is not None
            else None
        )
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT ai_readonly, ai_paused, ai_allowed_domains FROM accounts WHERE id = ?",
                (account_id,),
            ).fetchone()
            if not row:
                raise KeyError("账号不存在")
            new_readonly = int(row["ai_readonly"] or 0) if ai_readonly is None else (1 if ai_readonly else 0)
            new_paused = int(row["ai_paused"] or 0) if ai_paused is None else (1 if ai_paused else 0)
            new_domains = str(row["ai_allowed_domains"] or "") if norm_domains is None else norm_domains
            conn.execute(
                "UPDATE accounts SET ai_readonly = ?, ai_paused = ?, ai_allowed_domains = ?, updated_at = ? WHERE id = ?",
                (new_readonly, new_paused, new_domains, time.time(), account_id),
            )
            conn.commit()
        return self.get_account(account_id)  # type: ignore[return-value]

    def set_all_ai_paused(self, paused: bool) -> int:
        """Globally pause or resume AI access across all isolated windows and log a system audit entry."""
        val = 1 if bool(paused) else 0
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE accounts SET ai_paused = ?, updated_at = ?", (val, now))
            affected = int(cur.rowcount or 0)
            conn.commit()
        self.append_audit_event(
            account_id="*",
            account_label="全部独立窗口",
            tool_name="pause_all_ai" if paused else "resume_all_ai",
            action_type="system",
            status="ok",
            detail=(
                f"用户触发全局 AI 一键急停，已锁定 {affected} 个独立窗口"
                if paused
                else f"用户触发全局 AI 恢复，已解锁 {affected} 个独立窗口"
            ),
            duration_ms=0.0,
        )
        return affected

    def append_audit_event(
        self,
        account_id: str,
        account_label: str,
        tool_name: str,
        action_type: str,
        status: str,
        detail: str = "",
        duration_ms: float = 0.0,
    ) -> dict[str, Any]:
        """Persist a redacted MCP operation audit entry and trim audit_log to latest 500 rows."""
        now = time.time()
        safe_action = action_type if action_type in ("read", "write", "system") else "system"
        safe_status = (
            status
            if status in ("ok", "blocked_readonly", "blocked_paused", "blocked_lease", "blocked_domain", "error")
            else "error"
        )
        safe_detail = redact_proxy_url(str(detail or "").strip())[:240]
        dur = round(max(0.0, float(duration_ms or 0.0)), 2)

        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_log (
                    ts, account_id, account_label, tool_name, action_type, status, detail, duration_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    str(account_id or ""),
                    str(account_label or ""),
                    str(tool_name or ""),
                    safe_action,
                    safe_status,
                    safe_detail,
                    dur,
                ),
            )
            row_id = int(cur.lastrowid or 0)
            # Keep only the latest 500 runtime audit entries
            conn.execute(
                """
                DELETE FROM audit_log
                WHERE id NOT IN (
                    SELECT id FROM audit_log ORDER BY id DESC LIMIT 500
                )
                """
            )
            conn.commit()

        return {
            "id": row_id,
            "ts": now,
            "account_id": str(account_id or ""),
            "account_label": str(account_label or ""),
            "tool_name": str(tool_name or ""),
            "action_type": safe_action,
            "status": safe_status,
            "detail": safe_detail,
            "duration_ms": dur,
        }

    def batch_update_accounts(
        self,
        account_ids: list[str],
        action: str,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Batch update non-sensitive metadata (tags / pinned) for multiple accounts.

        Strictly never touches encrypted credential columns or proxy URLs.
        """
        act = str(action or "").strip().lower()
        if act not in {"add_tags", "remove_tags", "pin", "unpin"}:
            raise ValueError(f"不支持的批量操作: {action}，允许值: add_tags, remove_tags, pin, unpin")

        clean_ids = list(dict.fromkeys(str(aid).strip() for aid in (account_ids or []) if str(aid).strip()))
        if not clean_ids:
            raise ValueError("请至少选择一个独立窗口")

        norm_tags = _normalize_tags(tags) if act in {"add_tags", "remove_tags"} else []
        if act in {"add_tags", "remove_tags"} and not norm_tags:
            raise ValueError("请至少提供一个有效标签")

        now = time.time()
        updated_ids: list[str] = []
        with self._lock, self._connect() as conn:
            for aid in clean_ids:
                row = conn.execute("SELECT id, tags, pinned FROM accounts WHERE id = ?", (aid,)).fetchone()
                if not row:
                    continue
                if act == "pin":
                    conn.execute("UPDATE accounts SET pinned = 1, updated_at = ? WHERE id = ?", (now, aid))
                    updated_ids.append(aid)
                elif act == "unpin":
                    conn.execute("UPDATE accounts SET pinned = 0, updated_at = ? WHERE id = ?", (now, aid))
                    updated_ids.append(aid)
                elif act == "add_tags":
                    existing = _parse_tags_json(row["tags"])
                    merged = _normalize_tags([*existing, *norm_tags])
                    conn.execute(
                        "UPDATE accounts SET tags = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(merged, ensure_ascii=False), now, aid),
                    )
                    updated_ids.append(aid)
                elif act == "remove_tags":
                    remove_set = {t.lower() for t in norm_tags}
                    existing = _parse_tags_json(row["tags"])
                    remaining = [t for t in existing if t.lower() not in remove_set]
                    conn.execute(
                        "UPDATE accounts SET tags = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(remaining, ensure_ascii=False), now, aid),
                    )
                    updated_ids.append(aid)
            conn.commit()

        updated_accounts = [acc for aid in updated_ids if (acc := self.get_account(aid)) is not None]
        return {
            "updated_count": len(updated_accounts),
            "accounts": updated_accounts,
        }

    def rename_tag(self, old_tag: str, new_tag: str) -> int:
        """Rename or merge a tag across all accounts (deduplicating automatically, never touching secrets)."""
        src = str(old_tag or "").strip()
        dst_list = _normalize_tags([str(new_tag or "").strip()])
        if not src:
            raise ValueError("请指定原标签名称 old_tag")
        if not dst_list:
            raise ValueError("请提供有效的新标签名称 new_tag")
        dst = dst_list[0]
        src_low = src.lower()

        now = time.time()
        affected = 0
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT id, tags FROM accounts").fetchall()
            for row in rows:
                existing = _parse_tags_json(row["tags"])
                if not any(t.lower() == src_low for t in existing):
                    continue
                replaced = [dst if t.lower() == src_low else t for t in existing]
                merged = _normalize_tags(replaced)
                conn.execute(
                    "UPDATE accounts SET tags = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(merged, ensure_ascii=False), now, row["id"]),
                )
                affected += 1
            conn.commit()
        return affected

    def delete_tag(self, tag: str) -> int:
        """Remove a tag from all accounts (never touching secrets)."""
        target = str(tag or "").strip()
        if not target:
            raise ValueError("请指定要移除的标签名称 tag")
        target_low = target.lower()

        now = time.time()
        affected = 0
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT id, tags FROM accounts").fetchall()
            for row in rows:
                existing = _parse_tags_json(row["tags"])
                remaining = [t for t in existing if t.lower() != target_low]
                if len(remaining) == len(existing):
                    continue
                conn.execute(
                    "UPDATE accounts SET tags = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(remaining, ensure_ascii=False), now, row["id"]),
                )
                affected += 1
            conn.commit()
        return affected

    def list_audit_events(
        self,
        limit: int = 50,
        account_id: str | None = None,
        tool: str | None = None,
        status: str | None = None,
        q: str | None = None,
        since_hours: float | None = None,
        max_limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Return most recent MCP operation audit entries (newest first) with optional multi-field filters."""
        cap = max(1, min(int(max_limit or 500), 2000))
        lim = max(1, min(int(limit or 50), cap))
        acc_filter = (account_id or "").strip()
        tool_filter = (tool or "").strip()
        status_filter = (status or "").strip().lower()
        q_filter = (q or "").strip()

        clauses: list[str] = []
        params: list[Any] = []

        if since_hours is not None:
            try:
                hours_val = float(since_hours)
            except (TypeError, ValueError):
                hours_val = 0.0
            if 0 < hours_val < 876000:
                clauses.append("ts >= ?")
                params.append(time.time() - hours_val * 3600.0)

        if acc_filter:
            clauses.append("(account_id = ? OR LOWER(account_label) = LOWER(?))")
            params.extend([acc_filter, acc_filter])

        if tool_filter:
            escaped_tool = tool_filter.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("LOWER(tool_name) LIKE LOWER(?) ESCAPE '\\'")
            params.append(f"%{escaped_tool}%")

        if status_filter and status_filter not in {"all", "全部"}:
            if status_filter == "blocked":
                clauses.append("LOWER(status) LIKE 'blocked%'")
            else:
                clauses.append("LOWER(status) = ?")
                params.append(status_filter)

        if q_filter:
            escaped_q = q_filter.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like_q = f"%{escaped_q}%"
            clauses.append(
                "(LOWER(account_label) LIKE LOWER(?) ESCAPE '\\'"
                " OR LOWER(tool_name) LIKE LOWER(?) ESCAPE '\\'"
                " OR LOWER(action_type) LIKE LOWER(?) ESCAPE '\\'"
                " OR LOWER(status) LIKE LOWER(?) ESCAPE '\\'"
                " OR LOWER(detail) LIKE LOWER(?) ESCAPE '\\')"
            )
            params.extend([like_q, like_q, like_q, like_q, like_q])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id, ts, account_id, account_label, tool_name, action_type, status, detail, duration_ms
            FROM audit_log
            {where_sql}
            ORDER BY ts DESC, id DESC
            LIMIT ?
        """
        params.append(lim)

        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [
            {
                "id": int(r["id"]),
                "ts": float(r["ts"]),
                "account_id": r["account_id"],
                "account_label": r["account_label"],
                "tool_name": r["tool_name"],
                "action_type": r["action_type"],
                "status": r["status"],
                "detail": r["detail"],
                "duration_ms": float(r["duration_ms"] or 0.0),
            }
            for r in rows
        ]

    def clear_audit_events(self) -> int:
        """Delete all local runtime audit entries and return the number of rows deleted."""
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM audit_log")
            conn.commit()
            return int(cur.rowcount or 0)

    # ── Cross-Process AI Leases (v2.1 Anti-Collision) ────────────────────────

    def acquire_ai_lease(
        self,
        account_id: str,
        holder_id: str,
        *,
        holder_label: str = "",
        tool_name: str = "",
        ttl_sec: float = 95.0,
    ) -> tuple[bool, dict[str, Any]]:
        """Atomically acquire or renew a cross-process AI lease for an isolated window (BEGIN IMMEDIATE CAS)."""
        now = time.time()
        ttl = max(5.0, float(ttl_sec or 95.0))
        expires_at = now + ttl
        clean_acc = str(account_id or "").strip()
        clean_holder = str(holder_id or "").strip()
        clean_label = str(holder_label or "").strip()[:80]
        clean_tool = str(tool_name or "").strip()[:80]

        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=15, isolation_level=None)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA busy_timeout=15000")
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM ai_leases WHERE expires_at <= ?", (now,))
                row = conn.execute(
                    "SELECT * FROM ai_leases WHERE account_id = ?",
                    (clean_acc,),
                ).fetchone()
                if row is not None and row["holder_id"] != clean_holder:
                    existing = {
                        "account_id": row["account_id"],
                        "holder_id": row["holder_id"],
                        "holder_label": row["holder_label"],
                        "tool_name": row["tool_name"],
                        "acquired_at": float(row["acquired_at"]),
                        "expires_at": float(row["expires_at"]),
                    }
                    conn.execute("COMMIT")
                    return False, existing

                acquired_at = float(row["acquired_at"]) if row is not None else now
                conn.execute(
                    """
                    INSERT INTO ai_leases (account_id, holder_id, holder_label, tool_name, acquired_at, expires_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(account_id) DO UPDATE SET
                        holder_id = excluded.holder_id,
                        holder_label = excluded.holder_label,
                        tool_name = excluded.tool_name,
                        acquired_at = excluded.acquired_at,
                        expires_at = excluded.expires_at
                    """,
                    (clean_acc, clean_holder, clean_label, clean_tool, acquired_at, expires_at),
                )
                conn.execute("COMMIT")
                return True, {
                    "account_id": clean_acc,
                    "holder_id": clean_holder,
                    "holder_label": clean_label,
                    "tool_name": clean_tool,
                    "acquired_at": acquired_at,
                    "expires_at": expires_at,
                }
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def release_ai_lease(self, account_id: str, holder_id: str | None = None) -> bool:
        """Release an AI lease (matching holder_id when given, or force-release when holder_id is None)."""
        clean_acc = str(account_id or "").strip()
        with self._lock, self._connect() as conn:
            if holder_id is None:
                cur = conn.execute("DELETE FROM ai_leases WHERE account_id = ?", (clean_acc,))
            else:
                cur = conn.execute(
                    "DELETE FROM ai_leases WHERE account_id = ? AND holder_id = ?",
                    (clean_acc, str(holder_id)),
                )
            conn.commit()
            return int(cur.rowcount or 0) > 0

    def get_active_ai_leases(self) -> dict[str, dict[str, Any]]:
        """Purge expired leases and return all currently active AI leases keyed by account_id."""
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM ai_leases WHERE expires_at <= ?", (now,))
            rows = conn.execute("SELECT * FROM ai_leases ORDER BY acquired_at DESC").fetchall()
            conn.commit()
        return {
            r["account_id"]: {
                "account_id": r["account_id"],
                "holder_id": r["holder_id"],
                "holder_label": r["holder_label"],
                "tool_name": r["tool_name"],
                "acquired_at": float(r["acquired_at"]),
                "expires_at": float(r["expires_at"]),
            }
            for r in rows
        }

    # ── Global Proxy Profiles Pool (v2.6) ────────────────────────────────────

    @staticmethod
    def _proxy_profile_dict(row: sqlite3.Row, *, include_raw_url: bool = False) -> dict[str, Any]:
        raw = str(row["proxy_url"] or "")
        out: dict[str, Any] = {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "proxy_url_masked": redact_proxy_url(raw),
            "has_auth": proxy_has_auth(raw),
            "note": str(row["note"] or ""),
            "created_at": float(row["created_at"] or 0.0),
        }
        if include_raw_url:
            out["proxy_url"] = raw
        return out

    def list_proxy_profiles(self, *, include_raw_url: bool = False) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, proxy_url, note, created_at FROM proxy_profiles ORDER BY created_at ASC"
            ).fetchall()
        return [self._proxy_profile_dict(r, include_raw_url=include_raw_url) for r in rows]

    def get_proxy_profile(self, profile_id: str, *, include_raw_url: bool = False) -> dict[str, Any] | None:
        pid = str(profile_id or "").strip()
        if not pid:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id, name, proxy_url, note, created_at FROM proxy_profiles WHERE id = ?",
                (pid,),
            ).fetchone()
        return self._proxy_profile_dict(row, include_raw_url=include_raw_url) if row else None

    def save_proxy_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()
        if not name or len(name) > 32:
            raise ValueError("预设名称长度需在 1–32 个字符之间")
        raw_url = str(data.get("proxy_url") or "").strip()
        if not raw_url or raw_url.lower() == "direct":
            raise ValueError("请提供有效的代理地址（如 http://127.0.0.1:7890 或 socks5://...）")
        validated = validate_proxy_url(raw_url)
        note = str(data.get("note") or "").strip()[:120]
        raw_id = str(data.get("id") or "").strip()
        now = time.time()

        with self._lock, self._connect() as conn:
            if raw_id:
                existing = conn.execute("SELECT id, proxy_url FROM proxy_profiles WHERE id = ?", (raw_id,)).fetchone()
                if existing:
                    # Preserve credentials if client echoed back redacted URL unchanged
                    if "***@" in raw_url and raw_url == redact_proxy_url(str(existing["proxy_url"] or "")):
                        validated = str(existing["proxy_url"] or "")
                    conn.execute(
                        "UPDATE proxy_profiles SET name = ?, proxy_url = ?, note = ? WHERE id = ?",
                        (name, validated, note, raw_id),
                    )
                    conn.commit()
                    return self.get_proxy_profile(raw_id)  # type: ignore[return-value]
            pid = raw_id if (raw_id and raw_id.isalnum() and len(raw_id) <= 24) else f"pp{uuid.uuid4().hex[:10]}"
            conn.execute(
                "INSERT INTO proxy_profiles (id, name, proxy_url, note, created_at) VALUES (?, ?, ?, ?, ?)",
                (pid, name, validated, note, now),
            )
            conn.commit()
        return self.get_proxy_profile(pid)  # type: ignore[return-value]

    def delete_proxy_profile(self, profile_id: str) -> bool:
        pid = str(profile_id or "").strip()
        if not pid:
            return False
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM proxy_profiles WHERE id = ?", (pid,))
            conn.execute("UPDATE accounts SET proxy_profile_id = '' WHERE proxy_profile_id = ?", (pid,))
            conn.commit()
            return int(cur.rowcount or 0) > 0

    # ── Recent Launches & Usage Tracking (v2.6) ──────────────────────────────

    def touch_launched(self, account_id: str, mode: str = "normal") -> None:
        now = time.time()
        clean_mode = str(mode or "normal").strip()[:24] or "normal"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE accounts
                SET last_launched_at = ?, last_opened_at = ?, open_count = COALESCE(open_count, 0) + 1
                WHERE id = ?
                """,
                (now, now, account_id),
            )
            conn.execute(
                "INSERT INTO recent_launches (account_id, opened_at, mode) VALUES (?, ?, ?)",
                (account_id, now, clean_mode),
            )
            conn.execute(
                """
                DELETE FROM recent_launches
                WHERE id NOT IN (SELECT id FROM recent_launches ORDER BY opened_at DESC, id DESC LIMIT 100)
                """
            )
            conn.commit()

    def get_recent_accounts(self, days: int = 2) -> dict[str, Any]:
        """Return recently opened & frequently used isolated windows (zero URLs or secrets)."""
        d = max(1, min(int(days or 2), 30))
        now = time.time()
        cutoff = now - d * 86400.0
        # Previous calendar day window (local time)
        lt = time.localtime(now)
        today_start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        yesterday_start = today_start - 86400.0

        accounts = self.list_accounts()
        acc_map = {a["id"]: a for a in accounts}

        def _brief(acc: dict[str, Any]) -> dict[str, Any]:
            return {
                "id": acc["id"],
                "label": acc["label"],
                "email": acc["email"],
                "browser": acc["browser"],
                "color": acc["color"],
                "pinned": acc["pinned"],
                "tags": acc["tags"],
                "last_opened_at": acc["last_opened_at"],
                "open_count": acc["open_count"],
            }

        with self._lock, self._connect() as conn:
            recent_rows = conn.execute(
                "SELECT account_id, MAX(opened_at) AS last_at FROM recent_launches WHERE opened_at >= ? GROUP BY account_id ORDER BY last_at DESC LIMIT 8",
                (cutoff,),
            ).fetchall()
            yest_rows = conn.execute(
                "SELECT account_id, MAX(opened_at) AS last_at FROM recent_launches WHERE opened_at >= ? AND opened_at < ? GROUP BY account_id ORDER BY last_at DESC LIMIT 8",
                (yesterday_start, today_start),
            ).fetchall()

        recent_list = [_brief(acc_map[r["account_id"]]) for r in recent_rows if r["account_id"] in acc_map]
        if not recent_list:
            # Fallback to any previously opened accounts
            opened = [a for a in accounts if float(a.get("last_opened_at") or 0) > 0]
            opened.sort(key=lambda a: -float(a.get("last_opened_at") or 0))
            recent_list = [_brief(a) for a in opened[:8]]

        yesterday_list = [_brief(acc_map[r["account_id"]]) for r in yest_rows if r["account_id"] in acc_map]
        if not yesterday_list:
            yesterday_list = list(recent_list)

        top_candidates = [a for a in accounts if int(a.get("open_count") or 0) > 0]
        top_candidates.sort(key=lambda a: (-int(a.get("open_count") or 0), -float(a.get("last_opened_at") or 0)))
        top_used = [_brief(a) for a in top_candidates[:5]]

        return {
            "days": d,
            "yesterday": yesterday_list,
            "recent": recent_list,
            "top_used": top_used,
        }

    # ── Workspace Sets (v2.10) & Sanitized Inventory Import ──────────────────

    @staticmethod
    def _workspace_set_dict(row: sqlite3.Row) -> dict[str, Any]:
        try:
            parsed_ids = json.loads(row["account_ids"] or "[]")
            acc_ids = [str(x).strip() for x in parsed_ids if str(x).strip()] if isinstance(parsed_ids, list) else []
        except Exception:
            acc_ids = []
        return {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "account_ids": acc_ids,
            "color": str(row["color"] or ""),
            "created_at": float(row["created_at"] or 0.0),
        }

    def list_workspace_sets(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, account_ids, color, created_at FROM workspace_sets ORDER BY created_at ASC"
            ).fetchall()
        return [self._workspace_set_dict(r) for r in rows]

    def get_workspace_set(self, set_id: str) -> dict[str, Any] | None:
        sid = str(set_id or "").strip()
        if not sid:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id, name, account_ids, color, created_at FROM workspace_sets WHERE id = ?",
                (sid,),
            ).fetchone()
        return self._workspace_set_dict(row) if row else None

    def save_workspace_set(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()
        if not name or len(name) > 32:
            raise ValueError("情景组名称长度需在 1–32 个字符之间")
        raw_ids = data.get("account_ids")
        if not isinstance(raw_ids, list):
            raise ValueError("account_ids 必须为数组")
        clean_ids = list(dict.fromkeys(str(x).strip() for x in raw_ids if str(x).strip()))[:16]
        if not clean_ids:
            raise ValueError("情景组至少包含 1 个独立窗口")
        color = str(data.get("color") or "").strip()[:24]
        raw_id = str(data.get("id") or "").strip()
        ids_json = json.dumps(clean_ids, ensure_ascii=False)
        now = time.time()

        with self._lock, self._connect() as conn:
            if raw_id:
                existing = conn.execute("SELECT id FROM workspace_sets WHERE id = ?", (raw_id,)).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE workspace_sets SET name = ?, account_ids = ?, color = ? WHERE id = ?",
                        (name, ids_json, color, raw_id),
                    )
                    conn.commit()
                    return self.get_workspace_set(raw_id)  # type: ignore[return-value]
            sid = raw_id if (raw_id and raw_id.isalnum() and len(raw_id) <= 24) else f"ws{uuid.uuid4().hex[:10]}"
            conn.execute(
                "INSERT INTO workspace_sets (id, name, account_ids, color, created_at) VALUES (?, ?, ?, ?, ?)",
                (sid, name, ids_json, color, now),
            )
            conn.commit()
        return self.get_workspace_set(sid)  # type: ignore[return-value]

    def delete_workspace_set(self, set_id: str) -> bool:
        sid = str(set_id or "").strip()
        if not sid:
            return False
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM workspace_sets WHERE id = ?", (sid,))
            conn.commit()
            return int(cur.rowcount or 0) > 0

    def import_inventory_template(self, payload: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
        """Idempotently import non-sensitive isolated window templates (never overwrites existing accounts or secrets)."""
        if isinstance(payload, dict):
            raw_items = payload.get("accounts")
        elif isinstance(payload, list):
            raw_items = payload
        else:
            raw_items = None
        if not isinstance(raw_items, list):
            raise ValueError("脱敏模板格式无效：缺少 accounts 列表")

        existing = self.list_accounts()
        existing_emails = {str(a.get("email") or "").strip().lower() for a in existing if str(a.get("email") or "").strip()}
        existing_labels = {str(a.get("label") or "").strip().lower() for a in existing if str(a.get("label") or "").strip()}

        created_ids: list[str] = []
        skipped = 0
        for item in raw_items[:200]:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or "").strip()
            email = str(item.get("email") or "").strip()
            if not label and not email:
                continue
            if (email and email.lower() in existing_emails) or (label and label.lower() in existing_labels):
                skipped += 1
                continue

            safe_data: dict[str, Any] = {
                "label": label,
                "email": email,
                "browser": "chrome" if str(item.get("browser") or "").strip().lower() == "chrome" else "edge",
                "tags": item.get("tags") if isinstance(item.get("tags"), list) else [],
                "pinned": bool(item.get("pinned", False)),
                "color": str(item.get("color") or "#3b82f6").strip()[:24] or "#3b82f6",
                "quick_urls": item.get("quick_urls") if isinstance(item.get("quick_urls"), list) else [],
                "notes": str(item.get("notes") or "").strip(),
            }
            created_acc = self.create_account(safe_data)
            ai_ro = bool(item.get("ai_readonly", False))
            ai_dom = str(item.get("ai_allowed_domains") or "").strip()
            if ai_ro or ai_dom:
                self.set_ai_guard(created_acc["id"], ai_readonly=ai_ro, ai_allowed_domains=ai_dom)
            created_ids.append(created_acc["id"])
            if email:
                existing_emails.add(email.lower())
            if created_acc.get("label"):
                existing_labels.add(str(created_acc["label"]).strip().lower())

        return {
            "created": len(created_ids),
            "skipped": skipped,
            "created_ids": created_ids,
        }

    def delete_account(self, account_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            conn.commit()

    # ── Portable Encrypted Export / Import (between 2 Windows PCs) ───────────

    def export_portable(self, passphrase: str, playbooks_dir: Path | None = None) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM accounts ORDER BY created_at ASC").fetchall()
            accounts_plain = []
            for r in rows:
                accounts_plain.append(
                    {
                        "label": r["label"],
                        "email": r["email"],
                        "tier": r["tier"],
                        "browser": r["browser"],
                        "proxy_url": r["proxy_url"],
                        "app_url": r["app_url"],
                        "color": r["color"],
                        "notes": r["notes"],
                        "pinned": bool(r["pinned"]) if "pinned" in r.keys() else False,
                        "tags": _parse_tags_json(r["tags"]) if "tags" in r.keys() else [],
                        "password": dpapi_decrypt(r["password_enc"]) if r["password_enc"] else "",
                        "totp_secret": dpapi_decrypt(r["totp_secret_enc"]) if r["totp_secret_enc"] else "",
                        "backup_codes": dpapi_decrypt(r["backup_codes_enc"]) if r["backup_codes_enc"] else "",
                        "extra_keys": dpapi_decrypt(r["extra_keys_enc"]) if r["extra_keys_enc"] else "",
                    }
                )
        playbooks_plain: list[dict[str, Any]] = []
        try:
            from hub.playbooks import PlaybookStore

            pb_root = playbooks_dir if playbooks_dir is not None else (self.db_path.parent / "playbooks")
            pb_store = PlaybookStore(root_dir=pb_root)
            for pb in pb_store.list_all():
                playbooks_plain.append(
                    {
                        "bucket": pb.get("bucket", ""),
                        "site": pb.get("site", "general"),
                        "slug": pb.get("slug", ""),
                        "name": pb.get("name", ""),
                        "description": pb.get("description", ""),
                        "url": pb.get("url", ""),
                        "scope": pb.get("scope", "account"),
                        "account_ids": pb.get("account_ids", []),
                        "source": pb.get("source", "user"),
                        "status": pb.get("status", "verified"),
                        "updated_at": pb.get("updated_at", ""),
                        "verified_at": pb.get("verified_at", ""),
                        "content": pb.get("content", ""),
                    }
                )
        except Exception:
            playbooks_plain = []

        portable_settings = {k: v for k, v in self.get_settings().items() if k not in MACHINE_BOUND_SETTINGS}
        payload = {
            "exported_at": time.time(),
            "settings": portable_settings,
            "accounts": accounts_plain,
            "playbooks": playbooks_plain,
        }
        return encrypt_portable_bundle(payload, passphrase)

    def import_portable(
        self,
        bundle: dict[str, Any],
        passphrase: str,
        playbooks_dir: Path | None = None,
    ) -> dict[str, int]:
        payload = decrypt_portable_bundle(bundle, passphrase)
        imported = 0
        updated = 0
        if isinstance(payload.get("settings"), dict):
            safe_settings: dict[str, Any] = {}
            for k, v in payload["settings"].items():
                if k in MACHINE_BOUND_SETTINGS or k not in DEFAULT_SETTINGS:
                    continue
                try:
                    normalize_setting_value(k, v)
                except ValueError:
                    continue  # skip invalid legacy values instead of aborting the whole import
                safe_settings[k] = v
            if safe_settings:
                self.update_settings(safe_settings)

        existing_accounts = self.list_accounts()
        existing_by_id = {a["id"]: a["id"] for a in existing_accounts}
        existing_by_email = {
            a["email"].lower(): a["id"] for a in existing_accounts if (a.get("email") or "").strip()
        }
        existing_by_label_no_email = {
            a["label"].lower(): a["id"]
            for a in existing_accounts
            if not (a.get("email") or "").strip() and (a.get("label") or "").strip()
        }
        for item in payload.get("accounts", []):
            email = (item.get("email") or "").strip()
            label = (item.get("label") or "").strip()
            if not email and not label:
                continue
            item_id = (item.get("id") or "").strip()
            target_id = None
            if item_id and item_id in existing_by_id:
                target_id = existing_by_id[item_id]
            elif email and email.lower() in existing_by_email:
                target_id = existing_by_email[email.lower()]
            elif not email and label.lower() in existing_by_label_no_email:
                target_id = existing_by_label_no_email[label.lower()]

            safe_item = dict(item)
            if "proxy_url" in safe_item:
                try:
                    safe_item["proxy_url"] = validate_proxy_url(safe_item.get("proxy_url"))
                except ValueError:
                    safe_item["proxy_url"] = ""

            if target_id:
                self.update_account(target_id, safe_item)
                updated += 1
            else:
                created = self.create_account(safe_item)
                imported += 1
                existing_by_id[created["id"]] = created["id"]
                if email:
                    existing_by_email[email.lower()] = created["id"]
                elif label:
                    existing_by_label_no_email[label.lower()] = created["id"]

        playbooks_restored = 0
        raw_pbs = payload.get("playbooks")
        if isinstance(raw_pbs, list) and raw_pbs:
            try:
                from hub.playbooks import PlaybookStore, _atomic_write_with_history, _serialize_playbook, normalize_site, slugify_name

                pb_root = playbooks_dir if playbooks_dir is not None else (self.db_path.parent / "playbooks")
                pb_store = PlaybookStore(root_dir=pb_root)
                for item in raw_pbs:
                    if not isinstance(item, dict):
                        continue
                    content = str(item.get("content") or "").strip()
                    name = str(item.get("name") or item.get("slug") or "").strip()
                    if not content or not name:
                        continue
                    site = normalize_site(str(item.get("site") or "general"), str(item.get("url") or ""))
                    slug = slugify_name(str(item.get("slug") or name))
                    scope = "all" if item.get("scope") == "all" else "account"
                    account_ids = item.get("account_ids") if isinstance(item.get("account_ids"), list) else []
                    account_ids = [str(a).strip() for a in account_ids if str(a).strip()]
                    bucket = str(item.get("bucket") or "").strip() or pb_store._resolve_bucket(
                        scope, site, account_ids[0] if account_ids else None
                    )
                    source = "agent" if item.get("source") == "agent" else "user"
                    status = "verified" if item.get("status") == "verified" else "draft"
                    meta = {
                        "name": name,
                        "slug": slug,
                        "description": str(item.get("description") or "").strip(),
                        "site": site,
                        "url": str(item.get("url") or "").strip(),
                        "scope": scope,
                        "account_ids": account_ids,
                        "source": source,
                        "status": status,
                        "updated_at": str(item.get("updated_at") or ""),
                        "verified_at": str(item.get("verified_at") or ""),
                    }
                    path = pb_store._playbook_path(bucket, slug)
                    _atomic_write_with_history(path, _serialize_playbook(meta, content))
                    playbooks_restored += 1
            except Exception:
                pass

        result: dict[str, int] = {"imported": imported, "updated": updated}
        if playbooks_restored > 0:
            result["playbooks_imported"] = playbooks_restored
        return result

    # ── Auto Encrypted Cloud-Folder Sync (OneDrive / Nutstore / iCloud) ──────

    def get_sync_status(self) -> dict[str, Any]:
        settings = self.get_settings()
        folder = (settings.get("sync_folder") or "").strip()
        has_pw = bool((settings.get("sync_passphrase_enc") or "").strip())
        auto_on = settings.get("sync_auto") == "1"
        try:
            last_at = float(settings.get("sync_last_at") or "0")
        except ValueError:
            last_at = 0.0
        return {
            "sync_folder": folder,
            "sync_auto": "1" if auto_on else "0",
            "sync_has_passphrase": has_pw,
            "sync_configured": bool(folder and has_pw),
            "sync_last_at": last_at,
        }

    def configure_sync(
        self,
        sync_folder: str = "",
        sync_auto: Any = False,
        passphrase: str | None = None,
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {
            "sync_folder": (sync_folder or "").strip(),
            "sync_auto": "1" if (sync_auto is True or str(sync_auto).strip().lower() in ("1", "true", "yes")) else "0",
        }
        if passphrase is not None and passphrase != "":
            if len(passphrase) < 6:
                raise ValueError("同步加密口令至少需要 6 位字符")
            updates["sync_passphrase_enc"] = dpapi_encrypt(passphrase)
        self.update_settings(updates)
        return self.get_sync_status()

    def _resolve_sync_params(self, folder: str = "", passphrase: str = "") -> tuple[Path, str]:
        settings = self.get_settings()
        f_str = (folder or settings.get("sync_folder") or "").strip()
        if not f_str:
            raise ValueError("请先设置云盘同步目录路径")
        pw = passphrase
        if not pw:
            enc = (settings.get("sync_passphrase_enc") or "").strip()
            if not enc:
                raise ValueError("请先设置同步加密口令")
            pw = dpapi_decrypt(enc)
        return Path(os.path.expandvars(f_str)).expanduser(), pw

    def sync_push(self, folder: str = "", passphrase: str = "") -> dict[str, Any]:
        folder_path, pw = self._resolve_sync_params(folder=folder, passphrase=passphrase)
        folder_path.mkdir(parents=True, exist_ok=True)
        bundle = self.export_portable(pw)
        target = folder_path / "vault_sync.ghub"
        tmp_target = folder_path / "vault_sync.ghub.tmp"
        tmp_target.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_target, target)
        now = time.time()
        self.update_settings({"sync_last_at": str(now)})
        return {
            "ok": True,
            "path": str(target),
            "accounts_count": len(self.list_accounts()),
            "sync_last_at": now,
            "message": f"已加密推送到 {target}",
        }

    def sync_pull(self, folder: str = "", passphrase: str = "") -> dict[str, Any]:
        folder_path, pw = self._resolve_sync_params(folder=folder, passphrase=passphrase)
        target = folder_path / "vault_sync.ghub"
        if not target.exists():
            raise ValueError(f"云盘目录中未找到同步文件: {target}")
        bundle = json.loads(target.read_text(encoding="utf-8"))
        res = self.import_portable(bundle, pw)
        now = time.time()
        self.update_settings({"sync_last_at": str(now)})
        return {
            "ok": True,
            "path": str(target),
            "imported": res["imported"],
            "updated": res["updated"],
            "sync_last_at": now,
            "message": f"已从云盘合并导入（新增 {res['imported']}，更新 {res['updated']}）",
        }

    def maybe_auto_sync_push(self) -> bool:
        status = self.get_sync_status()
        if status["sync_auto"] == "1" and status["sync_configured"]:
            try:
                self.sync_push()
                return True
            except Exception:
                return False
        return False

    def has_dpapi_mismatch(self) -> bool:
        """Detect whether vault secrets appear copied from another Windows user/machine.

        Returns True only when at least one encrypted secret exists and every sampled secret fails
        DPAPI decryption on this machine.
        """
        samples: list[str] = []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT password_enc, totp_secret_enc, backup_codes_enc FROM accounts LIMIT 8"
            ).fetchall()
            for r in rows:
                for col in ("totp_secret_enc", "password_enc", "backup_codes_enc"):
                    val = (r[col] or "").strip()
                    if val:
                        samples.append(val)
                        if len(samples) >= 3:
                            break
                if len(samples) >= 3:
                    break
            if not samples:
                row = conn.execute(
                    "SELECT value FROM settings WHERE key = 'sync_passphrase_enc'"
                ).fetchone()
                if row and (row["value"] or "").strip():
                    samples.append(str(row["value"]).strip())
        if not samples:
            return False
        for blob in samples:
            try:
                dpapi_decrypt(blob)
                return False
            except Exception:
                continue
        return True


def _count_vault_accounts(db_file: Path) -> int:
    try:
        if not db_file.is_file():
            return 0
        conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=1.5)
        try:
            row = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()
    except Exception:
        return 0


def scan_legacy_data_candidates(
    current_data_dir: Path,
    base_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Scan common legacy data locations (e.g. old `_internal/data`) when current vault is empty."""
    cur_resolved = current_data_dir.resolve()
    root = (base_dir if base_dir is not None else BASE_DIR).resolve()
    candidates = [
        root / "_internal" / "data",
        root / "data",
        root.parent / "_internal" / "data",
        root.parent / "data",
        default_user_data_dir(),
    ]
    seen: set[Path] = {cur_resolved}
    found: list[dict[str, Any]] = []
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        db_file = resolved / "vault.db"
        cnt = _count_vault_accounts(db_file)
        if cnt > 0:
            found.append(
                {
                    "path": str(resolved),
                    "accounts_count": cnt,
                    "has_profiles": (resolved / "profiles").is_dir(),
                }
            )
    return found
