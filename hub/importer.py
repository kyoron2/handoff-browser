"""Local Edge / Chrome profile scanner and non-destructive cloner for Google Account Hub."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

import hub.store as store_mod
from hub.store import VaultStore

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_EMAIL_RE = re.compile(r"([A-Za-z0-9._%+-]+@(?:gmail\.com|googlemail\.com|[A-Za-z0-9.-]+\.[A-Za-z]{2,}))")
_USER_DATA_DIR_RE = re.compile(r'--user-data-dir=(?:"([^"]+)"|([^\s]+))', re.IGNORECASE)

_SKIP_DIR_NAMES = {
    "cache",
    "code cache",
    "gpucache",
    "grshadercache",
    "shadercache",
    "crashpad",
    "cachestorage",
    "dawnwebgpucache",
    "dawngraphitecache",
    "optimization_guide_model_store",
    "blob_storage",
}

_SKIP_FILE_NAMES = {
    "lock",
    "lockfile",
    "parent.lock",
    "web data",
    "web data-journal",
}

_SKIP_FILE_PREFIXES = (
    "singleton",
    "login data",
    "web data",
    "account web data",
)


def _should_skip_file(filename: str) -> bool:
    low = filename.lower()
    return low in _SKIP_FILE_NAMES or low.startswith(_SKIP_FILE_PREFIXES)


def default_user_data_dirs() -> dict[str, Path]:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
        return {
            "edge": base / "Microsoft Edge",
            "chrome": base / "Google" / "Chrome",
        }
    if sys.platform != "win32":
        cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        return {
            "edge": cfg / "microsoft-edge",
            "chrome": cfg / "google-chrome",
        }
    return {
        "edge": Path(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data")),
        "chrome": Path(os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data")),
    }


def _detect_default_browsers_running(user_data_dirs: dict[str, Path]) -> dict[str, bool]:
    """Detect whether msedge.exe / chrome.exe is currently running on the default User Data dir."""
    running = {"edge": False, "chrome": False}
    if os.name != "nt":
        return running

    ps_cmd = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe'\" "
        "| Where-Object { $_.CommandLine -and $_.CommandLine -notlike '*--type=*' } "
        "| Select-Object Name, CommandLine | ConvertTo-Json -Compress"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=_CREATE_NO_WINDOW,
        )
        raw = (res.stdout or "").strip()
        if not raw:
            return running
        items = json.loads(raw)
        if isinstance(items, dict):
            items = [items]

        resolved_defaults: dict[str, Path] = {}
        for k, p in user_data_dirs.items():
            try:
                resolved_defaults[k] = p.resolve()
            except OSError:
                resolved_defaults[k] = p

        for item in items:
            if not isinstance(item, dict):
                continue
            name = (item.get("Name") or "").lower()
            cmdline = item.get("CommandLine") or ""
            bkey = "edge" if "msedge" in name else ("chrome" if "chrome" in name else "")
            if not bkey:
                continue
            m = _USER_DATA_DIR_RE.search(cmdline)
            if not m:
                # No --user-data-dir flag => using default User Data dir
                running[bkey] = True
                continue
            dir_str = (m.group(1) or m.group(2) or "").strip()
            if not dir_str:
                running[bkey] = True
                continue
            try:
                if Path(dir_str).resolve() == resolved_defaults.get(bkey):
                    running[bkey] = True
            except OSError:
                pass
    except Exception:
        pass
    return running


def _extract_profile_google_email(profile_path: Path, account_name: str = "") -> str:
    """Inspect Preferences and a read-only copy of History to find a signed-in Google email."""
    # 1. Preferences -> account_info
    prefs_path = profile_path / "Preferences"
    if prefs_path.exists():
        try:
            prefs = json.loads(prefs_path.read_text(encoding="utf-8", errors="ignore"))
            for info in prefs.get("account_info", []) or []:
                if isinstance(info, dict) and info.get("email"):
                    cand = str(info["email"]).strip()
                    if _EMAIL_RE.fullmatch(cand):
                        return cand
            for cand in (
                (prefs.get("google") or {}).get("services", {}).get("username"),
                (prefs.get("signin") or {}).get("allowed_username"),
            ):
                if isinstance(cand, str) and _EMAIL_RE.fullmatch(cand.strip()):
                    return cand.strip()
        except Exception:
            pass

    # 2. History SQLite (copied to temp dir so we never lock running Edge/Chrome)
    history_path = profile_path / "History"
    if history_path.exists():
        try:
            with tempfile.TemporaryDirectory(prefix="ghub_scan_hist_") as tmp_dir:
                tmp_hist = Path(tmp_dir) / "History"
                shutil.copy2(history_path, tmp_hist)
                for suffix in ("-wal", "-shm"):
                    sidecar = profile_path / f"History{suffix}"
                    if sidecar.exists():
                        try:
                            shutil.copy2(sidecar, Path(tmp_dir) / f"History{suffix}")
                        except OSError:
                            pass
                conn = sqlite3.connect(str(tmp_hist), timeout=2)
                try:
                    rows = conn.execute(
                        "SELECT url, title FROM urls WHERE url LIKE '%mail.google.com%' OR url LIKE '%myaccount.google.com%' "
                        "ORDER BY last_visit_time DESC LIMIT 40"
                    ).fetchall()
                    for url, title in rows:
                        url_str = (url or "").lower()
                        if "servicelogin" in url_str or "signin" in url_str:
                            continue
                        m = _EMAIL_RE.search(title or "")
                        if m:
                            return m.group(1)
                finally:
                    conn.close()
        except Exception:
            pass

    # 3. Fallback: if account_name itself is a Gmail address
    if account_name and account_name.lower().endswith(("@gmail.com", "@googlemail.com")):
        return account_name
    return ""


def _estimate_clone_size_mb(profile_path: Path) -> float:
    total = 0
    for root, dirs, files in os.walk(profile_path):
        dirs[:] = [d for d in dirs if d.lower() not in _SKIP_DIR_NAMES]
        for fname in files:
            if _should_skip_file(fname):
                continue
            try:
                total += (Path(root) / fname).stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 1)


def scan_local_browser_profiles(
    user_data_dirs: dict[str, Path] | None = None,
    check_running: bool = True,
) -> dict[str, Any]:
    """Scan local Windows Edge and Chrome User Data directories for existing profiles."""
    dirs = user_data_dirs or default_user_data_dirs()
    running_map = _detect_default_browsers_running(dirs) if check_running else {"edge": False, "chrome": False}

    browsers_out: dict[str, Any] = {}
    flat_profiles: list[dict[str, Any]] = []

    for bkey in ("edge", "chrome"):
        udir = dirs.get(bkey)
        installed = bool(udir and udir.exists() and udir.is_dir())
        b_running = bool(running_map.get(bkey, False))
        profiles: list[dict[str, Any]] = []

        if installed and udir is not None:
            info_cache: dict[str, Any] = {}
            local_state = udir / "Local State"
            if local_state.exists():
                try:
                    state = json.loads(local_state.read_text(encoding="utf-8", errors="ignore"))
                    info_cache = (state.get("profile") or {}).get("info_cache") or {}
                except Exception:
                    info_cache = {}

            candidate_names: list[str] = []
            seen: set[str] = set()
            for pname in info_cache.keys():
                if pname not in seen and (udir / pname).is_dir():
                    candidate_names.append(pname)
                    seen.add(pname)
            # Also include Default / Profile * dirs if not listed in Local State
            for child in sorted(udir.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir() or child.name in seen:
                    continue
                if child.name == "Default" or child.name.startswith("Profile "):
                    candidate_names.append(child.name)
                    seen.add(child.name)

            for pname in candidate_names:
                p_path = udir / pname
                meta = info_cache.get(pname) if isinstance(info_cache.get(pname), dict) else {}
                display_name = str(meta.get("name") or pname).strip() or pname
                account_name = str(meta.get("user_name") or meta.get("gaia_name") or "").strip()
                google_email = _extract_profile_google_email(p_path, account_name=account_name)
                has_cookies = (p_path / "Network" / "Cookies").exists() or (p_path / "Cookies").exists()
                entry = {
                    "browser": bkey,
                    "profile_dir": pname,
                    "display_name": display_name,
                    "account_name": account_name,
                    "google_email": google_email,
                    "has_cookies": has_cookies,
                    "size_mb": _estimate_clone_size_mb(p_path),
                    "browser_running": b_running,
                }
                profiles.append(entry)
                flat_profiles.append(entry)

        browsers_out[bkey] = {
            "installed": installed,
            "user_data_dir": str(udir) if udir else "",
            "browser_running": b_running,
            "profiles": profiles,
        }

    return {
        "browsers": browsers_out,
        "profiles": flat_profiles,
    }


def clone_local_profile(
    browser: str,
    profile_dir: str,
    store: VaultStore,
    label: str = "",
    email: str = "",
    tier: str = "cold",
    proxy_url: str = "",
    user_data_dirs: dict[str, Path] | None = None,
) -> dict[str, Any]:
    """Non-destructively clone a local Edge/Chrome profile into an isolated Hub profile directory."""
    bkey = (browser or "").strip().lower()
    if bkey not in ("edge", "chrome"):
        raise ValueError("不支持的浏览器类型，仅支持 edge 或 chrome")

    pdir_name = (profile_dir or "").strip()
    if not pdir_name or pdir_name in (".", "..") or any(ch in pdir_name for ch in ("/", "\\", "\x00")) or Path(pdir_name).name != pdir_name:
        raise ValueError("无效的 profile_dir")

    dirs = user_data_dirs or default_user_data_dirs()
    src_user_data = dirs[bkey]
    if not src_user_data.exists():
        raise ValueError(f"未找到本机 {bkey.upper()} 用户数据目录")

    src_root_resolved = src_user_data.resolve()
    src_profile = (src_user_data / pdir_name).resolve()
    if not src_profile.is_relative_to(src_root_resolved) or not src_profile.is_dir():
        raise ValueError(f"未找到配置目录: {pdir_name}")

    # Inspect metadata before cloning to populate sensible defaults
    display_name = pdir_name
    account_name = ""
    local_state_src = src_user_data / "Local State"
    if local_state_src.exists():
        try:
            state = json.loads(local_state_src.read_text(encoding="utf-8", errors="ignore"))
            meta = ((state.get("profile") or {}).get("info_cache") or {}).get(pdir_name) or {}
            if isinstance(meta, dict):
                display_name = str(meta.get("name") or pdir_name).strip() or pdir_name
                account_name = str(meta.get("user_name") or meta.get("gaia_name") or "").strip()
        except Exception:
            pass

    detected_email = _extract_profile_google_email(src_profile, account_name=account_name)
    final_email = (email or detected_email or account_name or f"{display_name} ({bkey.upper()} {pdir_name})").strip()
    final_label = (label or (detected_email.split("@")[0] if detected_email else "") or display_name or pdir_name).strip()

    acc_id = uuid.uuid4().hex[:12]
    dst_root = store_mod.PROFILES_DIR / acc_id
    dst_default = dst_root / "Default"
    dst_default.mkdir(parents=True, exist_ok=True)

    skipped_files = 0
    cookies_copied = False
    src_has_cookies = (src_profile / "Network" / "Cookies").exists() or (src_profile / "Cookies").exists()

    # 1. Copy Local State (critical for same-PC DPAPI / ABE decryption of Cookies & Login Data)
    if local_state_src.exists():
        try:
            shutil.copy2(local_state_src, dst_root / "Local State")
        except OSError:
            skipped_files += 1

    # 2. Copy profile files into Default/, skipping caches and lock files
    for root, dirs_list, files in os.walk(src_profile):
        dirs_list[:] = [d for d in dirs_list if d.lower() not in _SKIP_DIR_NAMES]
        rel_root = Path(root).relative_to(src_profile)
        target_dir = dst_default / rel_root
        target_dir.mkdir(parents=True, exist_ok=True)

        for fname in files:
            if _should_skip_file(fname):
                continue
            src_file = Path(root) / fname
            dst_file = target_dir / fname
            rel_posix = (rel_root / fname).as_posix().lower()
            is_cookie_db = rel_posix in ("network/cookies", "cookies")
            try:
                shutil.copy2(src_file, dst_file)
                if is_cookie_db:
                    cookies_copied = True
            except OSError:
                skipped_files += 1

    warning = ""
    hint = ""
    if not cookies_copied:
        if src_has_cookies:
            warning = "未能复制 Cookies（原浏览器正在占用 Cookies 文件）。请先完全关闭主 Edge/Chrome 几秒后再重新导入，或在新窗口中手动登录一次。"
        else:
            warning = "源配置目录未检测到 Cookies 文件，打开隔离窗口后可能需要手动登录。"
    else:
        hint = "提示：Chrome 127+ / 新版 Edge 启用了系统级 App-Bound Encryption，如个别站点显示未登录，在独立窗口中补登一次即可长期保持。"

    final_tier = "hot" if tier == "hot" else "cold"
    acc = store.create_account(
        {
            "id": acc_id,
            "label": final_label,
            "email": final_email,
            "tier": final_tier,
            "browser": bkey,
            "proxy_url": (proxy_url or "").strip(),
            "notes": f"克隆自本机 {bkey.upper()} ({pdir_name})",
        }
    )

    size_mb = _estimate_clone_size_mb(dst_default)
    return {
        "ok": True,
        "account": acc,
        "cookies_copied": cookies_copied,
        "skipped_files": skipped_files,
        "warning": warning,
        "hint": hint,
        "size_mb": size_mb,
    }
