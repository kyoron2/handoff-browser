"""应用路径与跨升级数据目录解析配置。

负责区分源码运行、PyInstaller 打包运行与 site-packages 安装三种场景，
保证用户本地 vault.db 与浏览器隔离目录在升级版本时始终自动继承。
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any


def resolve_app_dirs(
    frozen: bool | None = None,
    executable: str | None = None,
    meipass: str | None = None,
) -> tuple[Path, Path]:
    """返回 (BASE_DIR, RESOURCE_DIR)，分别对应可写程序根目录与只读资源根目录。"""
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if is_frozen:
        exe_path = Path(executable if executable is not None else sys.executable).resolve()
        base_dir = exe_path.parent
        mp = meipass if meipass is not None else getattr(sys, "_MEIPASS", None)
        resource_dir = Path(mp).resolve() if mp else base_dir
        return base_dir, resource_dir
    root = Path(__file__).resolve().parent.parent.parent
    return root, root


def user_config_path() -> Path:
    """返回跨版本保留的用户级 config.json 路径。"""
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
    """读取用户级 JSON 配置；文件缺失或格式无效时返回空字典。"""
    cfg_file = config_path if config_path is not None else user_config_path()
    try:
        if not cfg_file.is_file():
            return {}
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_user_config(data: dict[str, Any], config_path: Path | None = None) -> Path:
    """原子写入用户级 JSON 配置文件。"""
    cfg_file = config_path if config_path is not None else user_config_path()
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = cfg_file.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_file, cfg_file)
    return cfg_file


def default_user_data_dir() -> Path:
    """返回操作系统标准的用户数据目录，避免覆盖升级时丢失数据。"""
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
    return any(part.lower() in ("site-packages", "dist-packages") for part in base_dir.parts)


def default_data_dir_for_base(base_dir: Path, frozen: bool | None = None) -> Path:
    """按运行形态计算默认数据目录（兼容便携模式 portable.flag 与历史 data/vault.db）。"""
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
    """按优先级解析可写数据目录：环境变量 > config.json > 便携目录 > OS 用户目录。"""
    raw = os.environ.get("HANDOFF_DATA_DIR", "") if env_value is None else env_value
    raw = (raw or "").strip()
    if raw:
        return Path(os.path.expandvars(raw)).expanduser().resolve()
    cfg_dir = str(read_user_config(config_path).get("data_dir") or "").strip()
    if cfg_dir:
        return Path(os.path.expandvars(cfg_dir)).expanduser().resolve()
    return default_data_dir_for_base(base_dir, frozen=frozen).resolve()


BASE_DIR, RESOURCE_DIR = resolve_app_dirs()


def resolve_web_dir(resource_dir: Path | None = None) -> Path:
    """按优先级解析前端静态资源目录：源码/PyInstaller web/ → wheel 内置 hub/_web/ → 回退路径。"""
    root = resource_dir if resource_dir is not None else RESOURCE_DIR
    direct = root / "web"
    if (direct / "index.html").is_file():
        return direct
    bundled = Path(__file__).resolve().parent.parent / "_web"
    if (bundled / "index.html").is_file():
        return bundled
    return direct


DATA_DIR = resolve_data_dir(BASE_DIR)
PROFILES_DIR = DATA_DIR / "profiles"
DB_PATH = DATA_DIR / "vault.db"
WEB_DIR = resolve_web_dir(RESOURCE_DIR)


def get_data_dir() -> Path:
    """返回当前生效的数据目录。"""
    return DATA_DIR


def get_profiles_dir() -> Path:
    """返回当前生效的隔离浏览器配置目录。"""
    return PROFILES_DIR


def get_db_path() -> Path:
    """返回当前生效的 vault.db 路径。"""
    return DB_PATH


def set_configured_data_dir(
    new_dir: str | None,
    *,
    config_path: Path | None = None,
    base_dir: Path | None = None,
    frozen: bool | None = None,
    update_globals: bool = True,
) -> Path:
    """持久化自定义数据目录（留空则恢复默认），并可选刷新模块级全局路径。"""
    global DATA_DIR, PROFILES_DIR, DB_PATH

    root_base = base_dir if base_dir is not None else BASE_DIR
    cleaned = (new_dir or "").strip()
    if cleaned:
        target = Path(os.path.expandvars(cleaned)).expanduser().resolve()
        if target.exists() and not target.is_dir():
            raise ValueError(f"目标路径不是文件夹：{target}")
        target.mkdir(parents=True, exist_ok=True)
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
    return target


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
    except sqlite3.Error:
        return 0


def scan_legacy_data_candidates(
    current_data_dir: Path,
    base_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """当前数据库为空时，扫描常见的旧版数据目录以便提示用户一键导入。"""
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
        cnt = _count_vault_accounts(resolved / "vault.db")
        if cnt > 0:
            found.append(
                {
                    "path": str(resolved),
                    "accounts_count": cnt,
                    "has_profiles": (resolved / "profiles").is_dir(),
                }
            )
    return found
