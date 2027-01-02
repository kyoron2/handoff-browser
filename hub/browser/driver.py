"""独立浏览器底层驱动：基于 psutil 跨进程扫描/杀树，基于 httpx 访问本地 CDP。

安全红线：
- 所有文件路径动态来自 ``profiles_dir``（严禁缓存全局 DATA_DIR）；
- 绝不读取或导出浏览器 Cookie / Login Data / Web Data；
- 复用 cached_port 前强制通过 psutil 校验对应进程的 ``--user-data-dir`` 归属；
- 启动纯净登录窗口时严禁注入任何 CDP 或自动化参数。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx
import psutil

from hub.browser.proxy import format_chromium_proxy_arg, probe_tcp_port, redact_proxy_url
from hub.core.errors import ConflictError, ProxyUnreachableError, ValidationError

if sys.platform == "win32":
    import ctypes
    import winreg
else:
    winreg = None  # type: ignore[assignment]

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_USER_DATA_DIR_RE = re.compile(r'--user-data-dir=(?:"([^"]+)"|([^\s]+))', re.IGNORECASE)
_CDP_PORT_RE = re.compile(r"--remote-debugging-port=(\d+)", re.IGNORECASE)
_EMAIL_RE = re.compile(r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})")
_BARE_HOST_URL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}(?::\d{1,5})?(?:[/?#].*)?$")

_EDGE_NO_SIGNIN_FLAGS: tuple[str, ...] = (
    "--disable-sync",
    "--disable-features=msImplicitSignin,msEdgeOnRampFRE,msEdgeOnRampNewProfileFRE,msEnableWebToBrowserSignIn,msSeamlessWebToBrowserSignIn,msQuickAuthToBrowserSignIn",
    "--no-pings",
)
SAFE_CACHE_SUBDIRS: tuple[str, ...] = (
    "Default/Cache",
    "Default/Code Cache",
    "Default/GPUCache",
    "Default/GrShaderCache",
    "ShaderCache",
    "GraphiteDawnCache",
)
_LOGIN_URL_MARKERS = (
    "accounts.google.com/v3/signin",
    "accounts.google.com/servicelogin",
    "/login",
    "/signin",
    "/sign-in",
    "/sign_in",
    "/oauth/authorize",
    "/challenge",
    "/checkpoint",
)
_LOGIN_TITLE_MARKERS = ("sign in", "log in", "登录", "验证您的身份")

_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000 if os.name == "nt" else 0
_DETACHED_PROCESS = 0x00000008 if os.name == "nt" else 0


def validate_profile_id(profile_id: str) -> str:
    pid = (profile_id or "").strip()
    if not _SAFE_ID_RE.fullmatch(pid):
        raise ValidationError("无效的 profile_id")
    return pid


def validate_browser_url(url: str | None, *, allow_empty: bool = False) -> str:
    """校验传递给浏览器的 URL，仅允许 http / https / about:blank。"""
    raw = (url or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise ValidationError("链接地址不能为空")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw) or raw.startswith("-"):
        raise ValidationError("不支持的链接地址（仅允许 http/https 或 about:blank）")
    if raw.lower() == "about:blank":
        return "about:blank"
    if "://" not in raw and _BARE_HOST_URL_RE.match(raw):
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValidationError("不支持的链接地址（仅允许 http/https 或 about:blank）")
    return raw


def _find_browser_from_registry(exe_name: str) -> str | None:
    if sys.platform != "win32" or winreg is None:
        return None
    subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                val, _ = winreg.QueryValueEx(key, None)
                if val and Path(val).exists():
                    return str(val)
        except OSError:
            continue
    return None


def detect_browsers() -> dict[str, str | None]:
    """探测系统中已安装的 Microsoft Edge 与 Google Chrome 可执行文件路径。"""
    if sys.platform == "darwin":
        edge = next(
            (p for p in ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",) if Path(p).exists()),
            None,
        )
        chrome = next(
            (p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",) if Path(p).exists()),
            None,
        )
        return {"edge": edge, "chrome": chrome}
    if sys.platform != "win32":
        return {
            "edge": shutil.which("microsoft-edge") or shutil.which("microsoft-edge-stable"),
            "chrome": shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser"),
        }
    edge = _find_browser_from_registry("msedge.exe") or next(
        (p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if Path(p).exists()),
        None,
    )
    chrome = _find_browser_from_registry("chrome.exe") or next(
        (
            p
            for p in (
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
            )
            if Path(p).exists()
        ),
        None,
    )
    return {"edge": edge, "chrome": chrome}


def _seed_edge_no_signin(profile_dir: Path) -> None:
    """预设 Edge 首启哨兵与偏好，阻止隐式登录 Windows 微软账号及自动同步。"""
    default_dir = profile_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    first_run = profile_dir / "First Run"
    if not first_run.exists():
        try:
            first_run.write_text("", encoding="utf-8")
        except OSError:
            pass
    prefs_path = default_dir / "Preferences"
    data: dict[str, Any] = {}
    if prefs_path.is_file():
        try:
            parsed = json.loads(prefs_path.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            return
        if not isinstance(parsed, dict):
            return
        data = parsed
    browser_sec = data.setdefault("browser", {})
    if isinstance(browser_sec, dict):
        browser_sec.setdefault("has_seen_welcome_page", True)
    signin_sec = data.setdefault("signin", {})
    if isinstance(signin_sec, dict):
        signin_sec["allowed"] = False
        signin_sec["allowed_on_next_startup"] = False
    profiles_sec = data.setdefault("profiles", {})
    if isinstance(profiles_sec, dict):
        profiles_sec["edge_implicit_sign_in_enabled"] = False
        profiles_sec["edge_web_to_browser_enabled"] = False
        profiles_sec["edge_seamless_web_to_browser_enabled_from_settings"] = False
    tmp_path = prefs_path.with_suffix(".handoff.tmp")
    try:
        tmp_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, prefs_path)
    except OSError:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return


def _make_startupinfo(*, minimized: bool = False) -> Any:
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 7 if minimized else 1  # SW_SHOWMINNOACTIVE / SW_SHOWNORMAL
    return si


def _spawn_detached(args: list[str], *, minimized: bool = False) -> subprocess.Popen[bytes]:
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": os.name != "nt",
    }
    si = _make_startupinfo(minimized=minimized)
    if si is not None:
        kwargs["startupinfo"] = si
    if os.name == "nt":
        flags = _CREATE_NEW_PROCESS_GROUP | _DETACHED_PROCESS
        try:
            return subprocess.Popen(args, creationflags=flags | _CREATE_BREAKAWAY_FROM_JOB, **kwargs)
        except OSError:
            return subprocess.Popen(args, creationflags=flags, **kwargs)
    return subprocess.Popen(args, start_new_session=True, **kwargs)


def _find_visible_windows(pids: set[int]) -> list[int]:
    if os.name != "nt" or not pids:
        return []
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        proc_id = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value in pids:
            found.append(hwnd)
        return True

    try:
        user32.EnumWindows(_cb, 0)
    except OSError:
        return []
    return found


def bring_window_to_front(pids: set[int]) -> bool:
    if os.name != "nt":
        return False
    hwnds = _find_visible_windows(pids)
    if not hwnds:
        return False
    user32 = ctypes.windll.user32
    hwnd = hwnds[0]
    try:
        user32.ShowWindow(hwnd, 9 if user32.IsIconic(hwnd) else 5)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        return True
    except OSError:
        return False


def pick_free_cdp_port(used_ports: set[int]) -> int:
    """分配一个本机 127.0.0.1 可用的空闲 CDP 调试端口。"""
    for _ in range(32):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        if port not in used_ports:
            return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def query_cdp_version(port: int, timeout: float = 0.6) -> dict[str, Any] | None:
    """通过 httpx（强制绕过系统代理）探活本地 CDP ``/json/version``。"""
    try:
        with httpx.Client(trust_env=False, timeout=timeout) as client:
            resp = client.get(f"http://127.0.0.1:{int(port)}/json/version")
            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, dict) else None
    except (httpx.HTTPError, ValueError):
        return None
    return None


def cdp_list_tabs(port: int, timeout: float = 2.0) -> list[dict[str, Any]]:
    """通过 httpx 查询指定 CDP 端口下所有 page 类型标签页。"""
    with httpx.Client(trust_env=False, timeout=timeout) as client:
        resp = client.get(f"http://127.0.0.1:{int(port)}/json/list")
        resp.raise_for_status()
        items = resp.json()
    if not isinstance(items, list):
        return []
    return [t for t in items if isinstance(t, dict) and t.get("type", "page") == "page"]


def cdp_open_new_tab(port: int, url: str, timeout: float = 3.0) -> dict[str, Any]:
    """通过 httpx 在运行中的 CDP 浏览器中打开新标签页。"""
    encoded = quote(url, safe="")
    with httpx.Client(trust_env=False, timeout=timeout) as client:
        resp = client.put(f"http://127.0.0.1:{int(port)}/json/new?{encoded}")
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}


def _dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            try:
                total += p.stat().st_size
            except OSError:
                continue
    return round(total / (1024 * 1024), 1)


def scan_profile_processes(profiles_dir: Path) -> tuple[dict[str, set[int]], dict[str, int]]:
    """使用 psutil 毫秒级扫描属于 ``profiles_dir`` 的所有浏览器 PID 与 CDP 端口。"""
    pids_by_id: dict[str, set[int]] = {}
    cdp_by_id: dict[str, int] = {}
    root_norm = os.path.normcase(str(profiles_dir.resolve()))
    sep = os.sep

    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if "edge" not in name and "chrome" not in name and "chromium" not in name:
                continue
            cmdline = proc.info.get("cmdline") or []
            if not cmdline:
                continue
            joined = " ".join(cmdline)
            m_dir = _USER_DATA_DIR_RE.search(joined)
            if not m_dir:
                continue
            raw_dir = (m_dir.group(1) or m_dir.group(2) or "").strip()
            if not raw_dir:
                continue
            dir_norm = os.path.normcase(str(Path(raw_dir).resolve()))
            if not dir_norm.startswith(root_norm + sep):
                continue
            rel = dir_norm[len(root_norm) + len(sep) :]
            acc_id = rel.split(sep, 1)[0]
            if not _SAFE_ID_RE.fullmatch(acc_id):
                continue
            pids_by_id.setdefault(acc_id, set()).add(int(proc.info["pid"]))
            m_port = _CDP_PORT_RE.search(joined)
            if m_port:
                cdp_by_id[acc_id] = int(m_port.group(1))
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError, ValueError):
            continue
    return pids_by_id, cdp_by_id


class BrowserDriver:
    """无数据库依赖的纯浏览器进程与 CDP 驱动层。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._procs: dict[str, subprocess.Popen[bytes]] = {}
        self._cdp_ports: dict[str, int] = {}
        self._scan_cache: tuple[float, dict[str, set[int]], dict[str, int]] = (0.0, {}, {})
        self._size_cache: dict[str, tuple[float, float]] = {}

    def _invalidate_cache(self) -> None:
        self._scan_cache = (0.0, {}, {})

    def _scan(self, profiles_dir: Path, *, force: bool = False) -> tuple[dict[str, set[int]], dict[str, int]]:
        now = time.monotonic()
        with self._lock:
            ts, pids, ports = self._scan_cache
            if not force and (now - ts) < 1.2:
                return pids, ports
        pids, ports = scan_profile_processes(profiles_dir)
        with self._lock:
            self._scan_cache = (now, pids, ports)
        return pids, ports

    def running_ids(self, profiles_dir: Path) -> list[str]:
        pids_map, ports_map = self._scan(profiles_dir)
        alive: list[str] = []
        for aid, pids in pids_map.items():
            if os.name != "nt" or aid in ports_map or _find_visible_windows(pids):
                alive.append(aid)
        return sorted(alive)

    def running_cdp_ports(self, profiles_dir: Path, *, force: bool = False) -> dict[str, int]:
        """返回经 psutil 归属校验的活跃 CDP 端口映射，防止劫持错号。"""
        _pids_map, ports_map = self._scan(profiles_dir, force=force)
        return dict(ports_map)

    def get_window_state(self, profiles_dir: Path, account_id: str, *, force: bool = False) -> dict[str, Any]:
        """精确识别独立窗口运行形态：stopped / manual_no_cdp / cdp_ready / cdp_stale。"""
        pid_str = validate_profile_id(account_id)
        pids_map, ports_map = self._scan(profiles_dir, force=force)
        pids = pids_map.get(pid_str, set())
        port = ports_map.get(pid_str)
        if not pids and not port:
            with self._lock:
                self._cdp_ports.pop(pid_str, None)
            return {
                "account_id": pid_str,
                "running": False,
                "window_mode": "stopped",
                "cdp_port": None,
                "cdp_ready": False,
                "cdp_http": "",
                "cdp_ws": "",
            }
        if port:
            ver = query_cdp_version(port, timeout=0.6)
            if ver is not None:
                return {
                    "account_id": pid_str,
                    "running": True,
                    "window_mode": "cdp_ready",
                    "cdp_port": port,
                    "cdp_ready": True,
                    "cdp_http": f"http://127.0.0.1:{port}",
                    "cdp_ws": str(ver.get("webSocketDebuggerUrl") or ""),
                }
            with self._lock:
                if self._cdp_ports.get(pid_str) == port:
                    self._cdp_ports.pop(pid_str, None)
            return {
                "account_id": pid_str,
                "running": bool(pids),
                "window_mode": "cdp_stale",
                "cdp_port": port,
                "cdp_ready": False,
                "cdp_http": f"http://127.0.0.1:{port}",
                "cdp_ws": "",
            }
        has_window = os.name != "nt" or bool(_find_visible_windows(pids))
        return {
            "account_id": pid_str,
            "running": has_window or bool(pids),
            "window_mode": "manual_no_cdp",
            "cdp_port": None,
            "cdp_ready": False,
            "cdp_http": "",
            "cdp_ws": "",
        }

    def get_cdp_info(self, profiles_dir: Path, account_id: str, *, force: bool = False) -> dict[str, Any] | None:
        """查询并验证账号的实时 CDP 调试端点（强制校验进程归属）。"""
        ports = self.running_cdp_ports(profiles_dir, force=force)
        port = ports.get(account_id)
        if not port:
            with self._lock:
                self._cdp_ports.pop(account_id, None)
            return None
        ver = query_cdp_version(port, timeout=0.6)
        if ver is None:
            with self._lock:
                if self._cdp_ports.get(account_id) == port:
                    self._cdp_ports.pop(account_id, None)
            return {"ready": False, "cdp_port": port, "cdp_http": f"http://127.0.0.1:{port}", "cdp_ws": ""}
        return {
            "ready": True,
            "cdp_port": port,
            "cdp_http": f"http://127.0.0.1:{port}",
            "cdp_ws": str(ver.get("webSocketDebuggerUrl") or ""),
        }

    def launch_window(
        self,
        *,
        profiles_dir: Path,
        account: dict[str, Any],
        effective_proxy: str,
        raw_proxy_setting: str,
        mode: str = "normal",
        target_url: str | None = None,
        enable_cdp: bool = False,
        minimize: bool | None = None,
        restart_if_no_cdp: bool = False,
        allow_direct_fallback: bool = False,
    ) -> dict[str, Any]:
        """启动独立浏览器窗口或复用已有存活窗口；精准识别手动无 CDP 冲突并拒绝静默降级直连。"""
        pid_str = validate_profile_id(account["id"])
        browsers = detect_browsers()
        exe = browsers.get(account.get("browser", "edge")) or browsers.get("edge") or browsers.get("chrome")
        if not exe:
            raise RuntimeError("未在系统中找到 Edge 或 Chrome 浏览器")

        eff_clean = (effective_proxy or "").strip()
        raw_clean = (raw_proxy_setting or "").strip()
        is_direct = eff_clean.lower() == "direct" or raw_clean.lower() == "direct"
        if is_direct:
            eff_clean = ""

        if eff_clean and not allow_direct_fallback:
            parsed = urlparse(eff_clean)
            if (parsed.hostname or "").lower() in ("127.0.0.1", "localhost") and parsed.port:
                host_port = f"{parsed.hostname}:{parsed.port}"
                if not probe_tcp_port(parsed.hostname or "127.0.0.1", int(parsed.port), timeout=0.6)[0]:
                    raise ProxyUnreachableError(
                        f"本地代理 {redact_proxy_url(eff_clean)} 不可达，已拒绝降级直连",
                        extra={"proxy": redact_proxy_url(eff_clean), "host_port": host_port},
                    )
        elif eff_clean and allow_direct_fallback:
            eff_clean = ""
            is_direct = True

        pids_map, ports_map = self._scan(profiles_dir, force=True)
        existing_pids = pids_map.get(pid_str, set())
        existing_port = ports_map.get(pid_str)
        restarted_for_cdp = False

        if existing_pids:
            if not enable_cdp:
                if minimize is False:
                    bring_window_to_front(existing_pids)
                info = self.get_cdp_info(profiles_dir, pid_str, force=False) if existing_port else None
                if target_url and existing_port and info and info.get("ready"):
                    try:
                        cdp_open_new_tab(existing_port, validate_browser_url(target_url))
                    except httpx.HTTPError:
                        pass
                return {
                    "ok": True,
                    "reused": True,
                    "account_id": pid_str,
                    "window_mode": "cdp_ready" if (info and info.get("ready")) else "manual_no_cdp",
                    "cdp_ready": bool(info and info.get("ready")),
                    "cdp_port": existing_port if (info and info.get("ready")) else None,
                    "cdp_http": (info or {}).get("cdp_http", "") if (info and info.get("ready")) else "",
                    "cdp_ws": (info or {}).get("cdp_ws", ""),
                    "proxy": redact_proxy_url(eff_clean) or "direct",
                    "message": f"已复用运行中的独立窗口：{account.get('label', pid_str)}",
                }

            # enable_cdp=True 且已有同目录运行进程：校验 CDP 存活，严禁撞 SingletonLock 空等 6s 或缓存死端口。
            if existing_port:
                info = self.get_cdp_info(profiles_dir, pid_str, force=False)
                if info and info.get("ready"):
                    if minimize is False:
                        bring_window_to_front(existing_pids)
                    if target_url:
                        try:
                            cdp_open_new_tab(existing_port, validate_browser_url(target_url))
                        except httpx.HTTPError:
                            pass
                    return {
                        "ok": True,
                        "reused": True,
                        "account_id": pid_str,
                        "window_mode": "cdp_ready",
                        "cdp_ready": True,
                        "cdp_port": existing_port,
                        "cdp_http": info["cdp_http"],
                        "cdp_ws": info["cdp_ws"],
                        "proxy": redact_proxy_url(eff_clean) or "direct",
                        "message": f"已复用运行中的 CDP 独立窗口：{account.get('label', pid_str)}",
                    }
                if not restart_if_no_cdp:
                    with self._lock:
                        self._cdp_ports.pop(pid_str, None)
                    raise ConflictError(
                        f"独立窗口「{account.get('label', pid_str)}」的 CDP 调试端口（{existing_port}）已失效无响应。"
                        "请关闭窗口或开启 restart_for_cdp 优雅重启后重试。",
                        error_code="CDP_PORT_STALE",
                        extra={
                            "account_id": pid_str,
                            "window_mode": "cdp_stale",
                            "stale_cdp_port": existing_port,
                            "can_restart_for_cdp": True,
                        },
                    )
                self.stop(profiles_dir, pid_str)
                time.sleep(0.35)
                restarted_for_cdp = True
                pids_map, ports_map = self._scan(profiles_dir, force=True)
            else:
                if not restart_if_no_cdp:
                    with self._lock:
                        self._cdp_ports.pop(pid_str, None)
                    raise ConflictError(
                        f"独立窗口「{account.get('label', pid_str)}」当前以手动无 CDP 模式运行，"
                        "受浏览器单实例锁（SingletonLock）限制无法直接挂载 AI 调试端口。"
                        "请先关闭该窗口，或使用「切换为 AI 调试模式（restart_for_cdp=True）」优雅重启。",
                        error_code="MANUAL_WINDOW_NO_CDP",
                        extra={
                            "account_id": pid_str,
                            "window_mode": "manual_no_cdp",
                            "can_restart_for_cdp": True,
                        },
                    )
                self.stop(profiles_dir, pid_str)
                time.sleep(0.35)
                restarted_for_cdp = True
                pids_map, ports_map = self._scan(profiles_dir, force=True)

        profile_dir = profiles_dir / pid_str
        profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            exe,
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-mode",
            "--new-window",
        ]
        if "msedge" in Path(exe).name.lower():
            _seed_edge_no_signin(profile_dir)
            args.extend(_EDGE_NO_SIGNIN_FLAGS)
        if eff_clean:
            args.append(f"--proxy-server={format_chromium_proxy_arg(eff_clean)}")
        elif is_direct:
            args.append("--no-proxy-server")

        cdp_port: int | None = None
        if enable_cdp:
            cdp_port = pick_free_cdp_port(set(ports_map.values()))
            args.extend([f"--remote-debugging-port={cdp_port}", "--remote-debugging-address=127.0.0.1"])

        dest = validate_browser_url(target_url or account.get("app_url") or "about:blank", allow_empty=True) or "about:blank"
        if mode == "app" and dest != "about:blank":
            args.append(f"--app={dest}")
        else:
            args.extend(["--", dest])

        do_min = bool(enable_cdp) if minimize is None else bool(minimize)
        proc = _spawn_detached(args, minimized=do_min)
        with self._lock:
            self._procs[pid_str] = proc
            if cdp_port:
                self._cdp_ports[pid_str] = cdp_port
        self._invalidate_cache()

        cdp_ws = ""
        cdp_ready = False
        if cdp_port:
            deadline = time.monotonic() + 6.0
            exited_at: float | None = None
            while time.monotonic() < deadline:
                ver = query_cdp_version(cdp_port, timeout=0.4)
                if ver is not None:
                    cdp_ws = str(ver.get("webSocketDebuggerUrl") or "")
                    cdp_ready = True
                    break
                if proc.poll() is not None:
                    if exited_at is None:
                        exited_at = time.monotonic()
                    elif (time.monotonic() - exited_at) >= 1.2:
                        # 进程已迅速退出且端口始终未监听（如被外部单实例锁拦截），立即中止空等。
                        break
                time.sleep(0.2)
            if not cdp_ready:
                with self._lock:
                    if self._cdp_ports.get(pid_str) == cdp_port:
                        self._cdp_ports.pop(pid_str, None)
                cdp_port = None

        return {
            "ok": True,
            "reused": False,
            "restarted_for_cdp": restarted_for_cdp,
            "account_id": pid_str,
            "pid": proc.pid,
            "window_mode": "cdp_ready" if cdp_ready else ("manual_no_cdp" if not enable_cdp else "cdp_stale"),
            "cdp_ready": cdp_ready,
            "cdp_port": cdp_port,
            "cdp_http": f"http://127.0.0.1:{cdp_port}" if cdp_port else "",
            "cdp_ws": cdp_ws,
            "proxy": redact_proxy_url(eff_clean) or "direct",
            "message": (
                f"已切换并重启为 AI 调试窗口：{account.get('label', pid_str)}"
                if restarted_for_cdp
                else f"已启动独立窗口：{account.get('label', pid_str)}"
            ),
        }

    def start_clean_login(
        self,
        *,
        profiles_dir: Path,
        profile_id: str,
        browser: str,
        effective_proxy: str,
        raw_proxy_setting: str,
        start_url: str,
    ) -> dict[str, Any]:
        """启动纯净无 CDP 的官方登录窗口（零自动化标志）。"""
        pid_str = validate_profile_id(profile_id)
        browsers = detect_browsers()
        exe = browsers.get(browser) or browsers.get("edge") or browsers.get("chrome")
        if not exe:
            raise RuntimeError("未在系统中找到 Edge 或 Chrome 浏览器")
        eff_clean = (effective_proxy or "").strip()
        raw_clean = (raw_proxy_setting or "").strip()
        is_direct = eff_clean.lower() == "direct" or raw_clean.lower() == "direct"
        if is_direct:
            eff_clean = ""

        profile_dir = profiles_dir / pid_str
        profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            exe,
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-mode",
            "--new-window",
        ]
        if "msedge" in Path(exe).name.lower():
            _seed_edge_no_signin(profile_dir)
            args.extend(_EDGE_NO_SIGNIN_FLAGS)
        if eff_clean:
            args.append(f"--proxy-server={format_chromium_proxy_arg(eff_clean)}")
        elif is_direct:
            args.append("--no-proxy-server")
        dest = validate_browser_url(start_url, allow_empty=True) or "about:blank"
        args.extend(["--", dest])
        proc = _spawn_detached(args, minimized=False)
        with self._lock:
            self._procs[pid_str] = proc
        self._invalidate_cache()
        return {
            "profile_id": pid_str,
            "browser": "chrome" if "chrome" in Path(exe).name.lower() else "edge",
            "proxy": redact_proxy_url(eff_clean) or "direct",
            "pid": proc.pid,
        }

    def stop(self, profiles_dir: Path, account_id: str) -> dict[str, Any]:
        """使用 psutil 递归优雅终止属于指定账号的浏览器进程树。"""
        pid_str = validate_profile_id(account_id)
        pids_map, _ = self._scan(profiles_dir, force=True)
        target_pids = set(pids_map.get(pid_str, set()))
        with self._lock:
            proc = self._procs.pop(pid_str, None)
            self._cdp_ports.pop(pid_str, None)
        if proc is not None and proc.poll() is None:
            target_pids.add(proc.pid)
        if not target_pids:
            return {"ok": True, "stopped": False, "account_id": pid_str}

        procs: list[psutil.Process] = []
        for pid in target_pids:
            try:
                root = psutil.Process(pid)
                procs.extend(root.children(recursive=True))
                procs.append(root)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        for p in procs:
            try:
                p.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        _gone, alive = psutil.wait_procs(procs, timeout=3.0)
        for p in alive:
            try:
                p.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        self._invalidate_cache()
        return {"ok": True, "stopped": True, "account_id": pid_str}

    def profile_size_mb(self, profiles_dir: Path, account_id: str) -> float:
        now = time.monotonic()
        cached = self._size_cache.get(account_id)
        if cached and (now - cached[0]) < 30.0:
            return cached[1]
        val = _dir_size_mb(profiles_dir / account_id)
        self._size_cache[account_id] = (now, val)
        return val

    def clear_profile_cache(self, profiles_dir: Path, account_id: str) -> dict[str, Any]:
        pid_str = validate_profile_id(account_id)
        if pid_str in self.running_ids(profiles_dir):
            raise ValidationError("请先关闭该独立窗口再清理缓存")
        profile_dir = (profiles_dir / pid_str).resolve()
        freed_bytes = 0
        removed: list[str] = []
        if profile_dir.is_dir():
            for rel in SAFE_CACHE_SUBDIRS:
                cand = (profile_dir / rel).resolve()
                if not cand.is_relative_to(profile_dir) or cand == profile_dir or cand.is_symlink() or not cand.is_dir():
                    continue
                sz = sum(p.stat().st_size for p in cand.rglob("*") if p.is_file() and not p.is_symlink())
                try:
                    shutil.rmtree(cand)
                    freed_bytes += sz
                    removed.append(rel)
                except OSError:
                    continue
        after = _dir_size_mb(profile_dir)
        self._size_cache[pid_str] = (time.monotonic(), after)
        return {"ok": True, "account_id": pid_str, "freed_bytes": freed_bytes, "freed_mb": round(freed_bytes / (1024 * 1024), 2), "size_mb": after, "removed_dirs": removed}

    def delete_profile_dir(self, profiles_dir: Path, account_id: str) -> None:
        pid_str = validate_profile_id(account_id)
        self.stop(profiles_dir, pid_str)
        self._size_cache.pop(pid_str, None)
        target = profiles_dir / pid_str
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)

    def detect_signed_in_account(self, profiles_dir: Path, profile_id: str) -> dict[str, Any]:
        """只读检查隔离目录 Preferences/Local State/History 识别已登录邮箱（不读 Cookie 明文）。"""
        pid_str = validate_profile_id(profile_id)
        profile_dir = profiles_dir / pid_str
        default_dir = profile_dir / "Default"
        email, name, reached = "", "", False

        prefs_path = default_dir / "Preferences"
        if prefs_path.is_file():
            try:
                prefs = json.loads(prefs_path.read_text(encoding="utf-8", errors="ignore"))
                for info in prefs.get("account_info") or []:
                    cand = str((info or {}).get("email") or "").strip() if isinstance(info, dict) else ""
                    if _EMAIL_RE.fullmatch(cand):
                        email, name = cand, str(info.get("full_name") or info.get("given_name") or "").strip()
                        break
            except ValueError:
                email = ""

        hist_path = default_dir / "History"
        if not email and hist_path.is_file():
            try:
                with tempfile.TemporaryDirectory(prefix=f"hf_hist_{pid_str}_") as tmp_dir:
                    tmp_hist = Path(tmp_dir) / "History"
                    shutil.copy2(hist_path, tmp_hist)
                    conn = sqlite3.connect(str(tmp_hist), timeout=2.0)
                    try:
                        for url, title in conn.execute("SELECT url, title FROM urls ORDER BY last_visit_time DESC LIMIT 40"):
                            u_low = (url or "").lower()
                            if ("mail.google.com" in u_low or "myaccount.google.com" in u_low) and "signin" not in u_low:
                                reached = True
                                m = _EMAIL_RE.search(title or "")
                                if m:
                                    email = m.group(1)
                                    break
                    finally:
                        conn.close()
            except (OSError, sqlite3.Error):
                email = email or ""

        return {
            "profile_id": pid_str,
            "detected": bool(email),
            "email": email,
            "name": name or (email.split("@")[0] if email else ""),
            "has_session": reached or bool(email),
            "running": pid_str in self.running_ids(profiles_dir),
        }

    def check_login_health(self, profiles_dir: Path, account_id: str, timeout: float = 4.0) -> dict[str, Any]:
        """零 Cookie 登录健康巡检：仅检查 CDP 标签 URL 路径（强制剥离 query/fragment）。"""
        now = time.time()
        info = self.get_cdp_info(profiles_dir, account_id, force=False)
        if not info or not info.get("ready"):
            return {"status": "stopped", "reason": "窗口未开启 CDP 调试端口", "tabs_checked": 0, "matched_url": "", "matched_title": "", "checked_at": now}
        try:
            tabs = cdp_list_tabs(int(info["cdp_port"]), timeout=timeout)
        except httpx.HTTPError:
            return {"status": "unknown", "reason": "CDP 端点暂不可达", "tabs_checked": 0, "matched_url": "", "matched_title": "", "checked_at": now}
        for tab in tabs:
            parsed = urlparse(str(tab.get("url") or "").strip())
            clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed.scheme and parsed.netloc else parsed.path
            title = str(tab.get("title") or "").strip()
            if any(m in clean_url.lower() for m in _LOGIN_URL_MARKERS) or any(m in title.lower() for m in _LOGIN_TITLE_MARKERS):
                return {"status": "needs_login", "reason": "检测到登录或验证页面", "tabs_checked": len(tabs), "matched_url": clean_url, "matched_title": title[:120], "checked_at": now}
        return {"status": "healthy", "reason": f"已检测 {len(tabs)} 个页面，登录状态正常", "tabs_checked": len(tabs), "matched_url": "", "matched_title": "", "checked_at": now}
