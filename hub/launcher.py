"""Isolated Edge / Chrome profile launcher, Re-auth orchestrator, and shortcut helper."""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import zlib
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

if sys.platform == "win32":
    from ctypes import wintypes
    import winreg
else:
    wintypes = None  # type: ignore[assignment]
    winreg = None  # type: ignore[assignment]

import hub.store as _store_mod
from hub.proxy import format_chromium_proxy_arg, redact_proxy_url, validate_proxy_url
from hub.store import BASE_DIR, PROFILES_DIR, VaultStore

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_EMAIL_RE = re.compile(r"([A-Za-z0-9._%+-]+@(?:gmail\.com|googlemail\.com|[A-Za-z0-9.-]+\.[A-Za-z]{2,}))")
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
_DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0)
_CREATE_BREAKAWAY_FROM_JOB = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
_USER_DATA_DIR_RE = re.compile(r'--user-data-dir=(?:"([^"]+)"|([^\s]+))', re.IGNORECASE)
_CDP_PORT_RE = re.compile(r"--remote-debugging-port=(\d+)", re.IGNORECASE)
_CDP_PORT_START = 19222
_CDP_PORT_END = 19322
_CDP_PORT_ALLOC_LOCK = threading.Lock()
_RESERVED_CDP_PORTS: dict[int, float] = {}
_CDP_PORT_RESERVE_TTL = 15.0
_PROXY_SERVER_CRED_RE = re.compile(r"(?i)(--proxy-server=[a-z][a-z0-9+.\-]*://)[^/\s@\"']+@")
_DWMWA_CLOAKED = 14
_SW_SHOWNORMAL = 1
_SW_SHOWMINNOACTIVE = 7
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class ProxyUnreachableError(RuntimeError):
    """Raised when a configured local proxy port is not listening before launching a browser."""

    def __init__(self, proxy_url: str, host_port: str) -> None:
        self.proxy_url = redact_proxy_url(proxy_url)
        self.host_port = redact_proxy_url(host_port)
        super().__init__(
            f"本地代理 {self.host_port} 未运行或无法连接。请先启动代理客户端，或改用直连启动。"
        )


def _parse_proxy_host_port(proxy_url: str) -> tuple[str, int | None]:
    raw = (proxy_url or "").strip()
    if not raw or raw.lower() == "direct":
        return "", None
    candidate = raw if "://" in raw else f"http://{raw}"
    try:
        parsed = urlparse(candidate)
        return (parsed.hostname or "").strip().lower(), parsed.port
    except Exception:
        return "", None


def probe_proxy_reachable(proxy_url: str, timeout: float = 0.6) -> tuple[bool, str]:
    """Check whether a configured loopback proxy port is listening.

    Non-loopback (remote) proxies are treated as reachable to avoid false positives or slow DNS.
    """
    host, port = _parse_proxy_host_port(proxy_url)
    if not host or not port:
        return True, ""
    host_port = f"{host}:{port}"
    if host not in _LOOPBACK_HOSTS:
        return True, host_port
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, host_port
    except OSError:
        return False, host_port


def detect_local_proxy(timeout: float = 0.25) -> dict[str, Any]:
    """Best-effort detection of an active local proxy (Windows system proxy or common ports)."""
    candidates: list[tuple[str, int, str]] = []
    if sys.platform == "win32" and winreg is not None:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
                if int(enabled or 0) == 1 and server:
                    # Handle either "127.0.0.1:7890" or "http=127.0.0.1:7890;https=..."
                    first = str(server).split(";")[0].strip()
                    if "=" in first:
                        first = first.split("=", 1)[1].strip()
                    h, p = _parse_proxy_host_port(first)
                    if h and p:
                        candidates.append((h, p, "system_proxy"))
        except OSError:
            pass
    for port in (7890, 7897, 10808, 10809):
        candidates.append(("127.0.0.1", port, "local_port"))

    seen: set[tuple[str, int]] = set()
    for host, port, source in candidates:
        if (host, port) in seen:
            continue
        seen.add((host, port))
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return {"found": True, "host": host, "port": str(port), "source": source}
        except OSError:
            continue
    return {"found": False, "host": "", "port": "", "source": ""}


def _is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def _release_cdp_port_reservation(port: int | None) -> None:
    if port is None:
        return
    with _CDP_PORT_ALLOC_LOCK:
        _RESERVED_CDP_PORTS.pop(int(port), None)


def _allocate_cdp_port(account_id: str, used_ports: set[int] | None = None) -> int:
    """Allocate a free localhost CDP port, preferring a deterministic slot in 19222-19322.

    Thread-safe: serialized with `_CDP_PORT_ALLOC_LOCK` and tracks recently reserved ports
    to prevent TOCTOU port collisions during concurrent browser launches.
    """
    now = time.monotonic()
    with _CDP_PORT_ALLOC_LOCK:
        expired = [p for p, ts in _RESERVED_CDP_PORTS.items() if (now - ts) > _CDP_PORT_RESERVE_TTL]
        for p in expired:
            _RESERVED_CDP_PORTS.pop(p, None)

        blocked = set(used_ports or ()) | set(_RESERVED_CDP_PORTS.keys())
        span = _CDP_PORT_END - _CDP_PORT_START + 1
        preferred = _CDP_PORT_START + (zlib.crc32(account_id.encode("utf-8")) % span)
        for offset in range(span):
            cand = _CDP_PORT_START + ((preferred - _CDP_PORT_START + offset) % span)
            if cand not in blocked and _is_port_free(cand):
                _RESERVED_CDP_PORTS[cand] = now
                return cand
        for _ in range(32):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = int(s.getsockname()[1])
            if port not in blocked:
                _RESERVED_CDP_PORTS[port] = now
                return port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
            _RESERVED_CDP_PORTS[port] = now
            return port


def _query_cdp_version(port: int, timeout: float = 0.8) -> dict[str, Any] | None:
    """Query localhost CDP /json/version bypassing any system proxy."""
    url = f"http://127.0.0.1:{port}/json/version"
    try:
        with _NO_PROXY_OPENER.open(url, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return None
    return None


_CN_SLUG_MAP = [
    ("抖音", "douyin"),
    ("小红书", "xiaohongshu"),
    ("微博", "weibo"),
    ("知乎", "zhihu"),
    ("微信", "wechat"),
    ("公众号", "mp-weixin"),
    ("哔哩哔哩", "bilibili"),
    ("b站", "bilibili"),
    ("淘宝", "taobao"),
    ("京东", "jd"),
    ("飞书", "feishu"),
    ("钉钉", "dingtalk"),
    ("谷歌", "google"),
    ("工作", "work"),
    ("主号", "main"),
    ("副号", "alt"),
    ("小号", "alt"),
    ("测试", "test"),
    ("个人", "personal"),
    ("视频", "video"),
]


def _make_readable_slug(label: str, cdp_http: str, app_url: str = "", email: str = "") -> str:
    """Build a human-recognizable, collision-free ASCII MCP server name even for Chinese labels."""
    text = (label or "").strip().lower()
    mapped_parts: list[str] = []
    for cn, en in _CN_SLUG_MAP:
        if cn in text:
            mapped_parts.append(en)
    ascii_part = re.sub(r"[^a-z0-9_-]+", "-", text).strip("-")
    if ascii_part:
        mapped_parts.append(ascii_part)

    # Fallback to domain from app_url or email prefix if label had no recognized keywords/ASCII
    if not mapped_parts and app_url and app_url not in ("about:blank",):
        host = re.sub(r"^https?://", "", app_url.strip().lower()).split("/")[0].split(":")[0]
        host = re.sub(r"^www\.", "", host)
        dom = host.split(".")[0] if host else ""
        dom_clean = re.sub(r"[^a-z0-9_-]+", "-", dom).strip("-")
        if dom_clean:
            mapped_parts.append(dom_clean)

    if not mapped_parts and email and "@" in email:
        em = re.sub(r"[^a-z0-9_-]+", "-", email.split("@")[0].lower()).strip("-")
        if em:
            mapped_parts.append(em)

    base = "-".join(dict.fromkeys(p for p in mapped_parts if p)) or "browser"
    port_m = re.search(r":(\d+)$", (cdp_http or "").strip())
    if not mapped_parts and port_m:
        base = f"browser-{port_m.group(1)}"
    return f"handoff-{base}"


def build_agent_snippets(
    cdp_http: str,
    cdp_ws: str,
    label: str = "profile",
    app_url: str = "",
    email: str = "",
) -> dict[str, str]:
    """Build ready-to-paste MCP & Playwright configs for connecting an AI Agent to a localhost CDP profile."""
    slug = _make_readable_slug(label, cdp_http, app_url=app_url, email=email)

    claude_code = f"claude mcp add {slug} -- npx -y @playwright/mcp@latest --cdp-endpoint {cdp_http}"
    playwright_mcp = json.dumps(
        {
            "mcpServers": {
                slug: {
                    "command": "npx",
                    "args": ["-y", "@playwright/mcp@latest", "--cdp-endpoint", cdp_http],
                }
            }
        },
        indent=2,
        ensure_ascii=False,
    )
    chrome_devtools_mcp = json.dumps(
        {
            "mcpServers": {
                slug: {
                    "command": "npx",
                    "args": ["-y", "chrome-devtools-mcp@latest", "--browserUrl", cdp_http],
                }
            }
        },
        indent=2,
        ensure_ascii=False,
    )
    ws_comment = f"# WebSocket: {cdp_ws}\n" if cdp_ws else ""
    playwright_py = (
        f"{ws_comment}"
        "from playwright.sync_api import sync_playwright\n\n"
        "with sync_playwright() as p:\n"
        f'    browser = p.chromium.connect_over_cdp("{cdp_http}")\n'
        "    context = browser.contexts[0]\n"
        "    page = context.pages[0] if context.pages else context.new_page()\n"
        '    print("Connected:", page.title(), page.url)\n'
    )
    return {
        "claude_code": claude_code,
        "playwright_mcp": playwright_mcp,
        "chrome_devtools_mcp": chrome_devtools_mcp,
        "playwright_py": playwright_py,
    }


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def _make_visible_startupinfo() -> Any:
    """Ensure spawned GUI browser windows always start visible (SW_SHOWNORMAL), even from pythonw/wscript."""
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = _SW_SHOWNORMAL
    return si


def _make_minimized_startupinfo() -> Any:
    """Start CDP/MCP browser windows minimized without stealing focus (SW_SHOWMINNOACTIVE)."""
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = _SW_SHOWMINNOACTIVE
    return si


def _spawn_detached_browser(args: list[str], startupinfo: Any = None) -> subprocess.Popen[Any]:
    """Spawn a browser process detached from the caller's shell/Job Object so CLI exit never kills it.

    On Windows, attempts ``CREATE_BREAKAWAY_FROM_JOB | DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP``
    first. If the parent process is inside a Job Object that disallows breakaway (WinError 5),
    falls back cleanly to ``DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP``.
    """
    common_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        base_flags = _CREATE_NEW_PROCESS_GROUP | _DETACHED_PROCESS
        breakaway_flags = base_flags | _CREATE_BREAKAWAY_FROM_JOB
        try:
            return subprocess.Popen(
                args,
                creationflags=breakaway_flags,
                startupinfo=startupinfo,
                **common_kwargs,
            )
        except OSError as exc:
            # WinError 5 (ERROR_ACCESS_DENIED) occurs when the parent Job Object forbids breakaway.
            if getattr(exc, "winerror", None) != 5 and not isinstance(exc, PermissionError):
                raise
            return subprocess.Popen(
                args,
                creationflags=base_flags,
                startupinfo=startupinfo,
                **common_kwargs,
            )
    return subprocess.Popen(
        args,
        start_new_session=True,
        **common_kwargs,
    )


def _minimize_windows(hwnds: list[int]) -> bool:
    """Minimize browser windows without stealing focus. Returns True if any window was minimized."""
    if not hwnds or os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    minimized = False
    for hwnd in hwnds:
        try:
            if not user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, _SW_SHOWMINNOACTIVE)
            minimized = True
        except Exception:
            pass
    return minimized


def _find_visible_windows(pids: set[int]) -> list[int]:
    """Return real, visible, non-cloaked, titled browser top-level HWNDs belonging to any PID in pids."""
    if not pids or os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    dwmapi = getattr(ctypes.windll, "dwmapi", None)
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd: int, _lparam: int) -> bool:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        if not user32.IsWindowVisible(hwnd) or user32.GetWindowTextLengthW(hwnd) <= 0:
            return True
        # Filter out non-browser helper/tooltip windows
        cbuf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cbuf, 64)
        if cbuf.value and not cbuf.value.startswith("Chrome_WidgetWin"):
            return True
        # Skip DWM-cloaked (virtual desktop / UWP suspended) windows
        if dwmapi is not None:
            cloaked = wintypes.DWORD(0)
            if dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0:
                if cloaked.value != 0:
                    return True
        # Skip tiny/0x0 hidden helper windows (allow minimized iconic windows)
        if not user32.IsIconic(hwnd):
            rc = _RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
                if (rc.right - rc.left) < 200 or (rc.bottom - rc.top) < 150:
                    return True
        found.append(hwnd)
        return True

    try:
        user32.EnumWindows(_cb, 0)
    except Exception:
        pass
    return found


def _bring_window_to_front(hwnd: int) -> bool:
    """Restore (if minimized) and attempt to activate a top-level Windows window. Returns True if foregrounded."""
    if not hwnd or os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        return user32.GetForegroundWindow() == hwnd
    except Exception:
        return False


def _validate_profile_id(profile_id: str) -> str:
    pid = (profile_id or "").strip()
    if not _SAFE_ID_RE.fullmatch(pid):
        raise ValueError("无效的 profile_id")
    return pid


_BARE_HOST_URL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}(?::\d{1,5})?(?:[/?#].*)?$")


def validate_browser_url(url: str | None, allow_empty: bool = False) -> str:
    """Validate a URL before it is handed to Chromium as a command-line argument.

    Only ``http://``, ``https://`` and ``about:blank`` are allowed. Anything else (other schemes,
    values starting with ``-`` that Chromium would parse as switches, control characters) is rejected.
    A bare host such as ``mail.google.com`` is normalized to ``https://mail.google.com``.
    """
    raw = (url or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("链接地址不能为空")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError("链接地址包含非法字符")
    if raw.startswith("-"):
        raise ValueError("不支持的链接地址（仅允许 http/https 或 about:blank）")
    if raw.lower() == "about:blank":
        return "about:blank"
    if "://" not in raw and _BARE_HOST_URL_RE.match(raw):
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError("不支持的链接地址（仅允许 http/https 或 about:blank）")
    return raw


def ps_quote(value: Any) -> str:
    """Return ``value`` as a safe PowerShell single-quoted string literal (including the quotes).

    Single quotes are doubled (the only escape inside a PS single-quoted string). CR/LF/NUL are
    stripped, and Unicode "smart" single quotes (which PowerShell also treats as quote delimiters)
    are doubled as well.
    """
    text = str(value if value is not None else "")
    text = text.replace("\r", "").replace("\n", "").replace("\x00", "")
    out: list[str] = []
    for ch in text:
        out.append(ch)
        if ch in ("'", "\u2018", "\u2019", "\u201a", "\u201b"):
            out.append(ch)
    return "'" + "".join(out) + "'"


def _strip_proxy_credentials(proxy_url: str) -> str:
    """Remove `user:pass@` from a proxy URL so plaintext passwords are never written to shortcuts."""
    raw = (proxy_url or "").strip()
    if not raw or raw.lower() == "direct" or "@" not in raw:
        return raw
    if "://" in raw:
        scheme, rest = raw.split("://", 1)
        if "@" in rest:
            return f"{scheme}://{rest.rsplit('@', 1)[1]}"
        return raw
    return raw.rsplit("@", 1)[1]


def build_shortcut_ps_script(
    lnk_path: str,
    target_path: str,
    arguments: str = "",
    working_directory: str = "",
    icon_location: str = "",
    description: str = "",
) -> str:
    """Build a PowerShell script that creates a Windows .lnk with every field safely quoted.

    Any proxy credentials embedded in ``--proxy-server=scheme://user:pass@host:port`` are stripped
    so plaintext proxy passwords are never persisted into Desktop ``.lnk`` files.
    """
    safe_arguments = _PROXY_SERVER_CRED_RE.sub(r"\1", arguments or "")
    safe_description = redact_proxy_url(description) if description else ""
    lines = [
        "$ws = New-Object -ComObject WScript.Shell",
        f"$s = $ws.CreateShortcut({ps_quote(lnk_path)})",
        f"$s.TargetPath = {ps_quote(target_path)}",
        f"$s.Arguments = {ps_quote(safe_arguments)}",
    ]
    if working_directory:
        lines.append(f"$s.WorkingDirectory = {ps_quote(working_directory)}")
    if icon_location:
        lines.append(f"$s.IconLocation = {ps_quote(icon_location)}")
    if safe_description:
        lines.append(f"$s.Description = {ps_quote(safe_description)}")
    lines.append("$s.Save()")
    return "; ".join(lines)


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
    if sys.platform == "darwin":
        edge = None
        for cand in (
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            str(Path.home() / "Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ):
            if Path(cand).exists():
                edge = cand
                break
        chrome = None
        for cand in (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ):
            if Path(cand).exists():
                chrome = cand
                break
        return {"edge": edge, "chrome": chrome}

    if sys.platform != "win32":
        edge = shutil.which("microsoft-edge") or shutil.which("microsoft-edge-stable")
        chrome = (
            shutil.which("google-chrome")
            or shutil.which("google-chrome-stable")
            or shutil.which("chromium")
            or shutil.which("chromium-browser")
        )
        return {"edge": edge, "chrome": chrome}

    edge = _find_browser_from_registry("msedge.exe")
    if not edge:
        for cand in (
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ):
            if Path(cand).exists():
                edge = cand
                break

    chrome = _find_browser_from_registry("chrome.exe")
    if not chrome:
        for cand in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ):
            if Path(cand).exists():
                chrome = cand
                break

    return {"edge": edge, "chrome": chrome}


def _dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 1)


_EDGE_NO_SIGNIN_FLAGS = [
    "--disable-sync",
    "--disable-features=msImplicitSignIn,msAutoSignIn,msFreAutoSignIn,msEdgeAccountConsistency",
]


def _get_foreground_pid() -> int | None:
    """Return the PID owning the current Windows foreground window, or None."""
    if os.name != "nt" or wintypes is None:
        return None
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) if pid.value else None
    except Exception:
        return None


_EDGE_MEMORY_PREFS_PATCH: dict[str, Any] = {
    "background_mode": {"enabled": False},
    "startup_boost": {"enabled": False},
    "session": {"restore_on_startup": 1},
    "net": {"network_prediction_options": 2},
    "browser": {"show_hub_apps_tower": False},
    "edge": {
        "sleeping_tabs": {"enabled": True, "timeout": 300},
        "efficiency_mode": 1,
        "sidebar": {"hidden": True},
        "hub_sidebar": {"enabled": False},
        "discover_enabled": False,
    },
}


def _deep_merge_dict(dst: dict[str, Any], patch: dict[str, Any]) -> None:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge_dict(dst[k], v)
        else:
            dst[k] = v


def _apply_edge_memory_prefs(profile_dir: Path) -> None:
    """Safely enable Sleeping Tabs (5m) and hide Edge Sidebar/Copilot in this profile only."""
    prefs_path = profile_dir / "Default" / "Preferences"
    if not prefs_path.exists():
        return
    try:
        data = json.loads(prefs_path.read_text(encoding="utf-8", errors="ignore"))
        if not isinstance(data, dict):
            return
        _deep_merge_dict(data, _EDGE_MEMORY_PREFS_PATCH)
        tmp = prefs_path.with_suffix(".handoff.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, prefs_path)
    except Exception:
        pass


def _seed_edge_no_signin(profile_dir: Path) -> None:
    """Pre-seed a brand-new Edge sandbox so Edge skips FRE and never auto-signs into the Windows MSA."""
    default_dir = profile_dir / "Default"
    prefs_path = default_dir / "Preferences"
    if prefs_path.exists():
        return
    try:
        default_dir.mkdir(parents=True, exist_ok=True)
        # Sentinel file tells Edge/Chromium first-run wizard has already completed
        first_run = profile_dir / "First Run"
        if not first_run.exists():
            first_run.write_text("", encoding="utf-8")
        seed = {
            "signin": {
                "allowed": False,
                "allowed_on_next_startup": False,
            },
            "browser": {
                "has_seen_welcome_page": True,
                "fre": {"has_completed_fre": True},
                "show_hub_apps_tower": False,
            },
            "background_mode": {
                "enabled": False,
            },
            "startup_boost": {
                "enabled": False,
            },
            "session": {
                "restore_on_startup": 1,
            },
            "net": {
                "network_prediction_options": 2,
            },
            "edge": {
                "implicit_signin_enabled": False,
                "sync": {"enabled": False},
                "sleeping_tabs": {"enabled": True, "timeout": 300},
                "efficiency_mode": 1,
                "sidebar": {"hidden": True},
                "hub_sidebar": {"enabled": False},
                "discover_enabled": False,
            },
            "sync": {
                "suppress_start": True,
            },
        }
        prefs_path.write_text(json.dumps(seed, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


class BrowserLauncher:
    def __init__(self, store: VaultStore) -> None:
        self.store = store
        self._lock = threading.Lock()
        self._account_locks: dict[str, threading.RLock] = {}
        self._procs: dict[str, subprocess.Popen[Any]] = {}
        self._cdp_ports: dict[str, int] = {}
        self._last_active: dict[str, float] = {}
        self._os_scan_cache: dict[str, set[int]] = {}
        self._os_cdp_cache: dict[str, int] = {}
        self._os_scan_ts: float = 0.0
        self._size_cache: dict[str, tuple[float, float]] = {}

    def _get_account_lock(self, account_id: str) -> threading.RLock:
        with self._lock:
            lock = self._account_locks.get(account_id)
            if lock is None:
                lock = threading.RLock()
                self._account_locks[account_id] = lock
            return lock

    def enforce_max_active_windows(
        self,
        target_account_id: str,
        max_windows: int | None = None,
        foreground_pid: int | None = None,
    ) -> list[str]:
        """Gracefully close oldest idle browser windows when running count >= max_active_windows.

        Exempts:
        1. ``target_account_id`` itself
        2. Pinned accounts (``account.get("pinned")``)
        3. Any account currently owning the Windows foreground window
        """
        if max_windows is None:
            try:
                max_windows = int(self.store.get_settings().get("max_active_windows", "0") or "0")
            except (TypeError, ValueError):
                max_windows = 0
        if max_windows <= 0:
            return []

        running = self.running_ids()
        if target_account_id in running or len(running) < max_windows:
            return []

        fg_pid = _get_foreground_pid() if foreground_pid is None else foreground_pid
        candidates: list[tuple[float, str]] = []
        for aid in running:
            if aid == target_account_id:
                continue
            acc = self.store.get_account(aid)
            if acc and acc.get("pinned"):
                continue
            if fg_pid:
                pids = self._find_profile_pids(aid, force=False)
                if fg_pid in pids:
                    continue
            last_ts = self._last_active.get(aid)
            if last_ts is None:
                last_ts = float((acc or {}).get("last_launched_at") or 0.0)
            candidates.append((last_ts, aid))

        candidates.sort(key=lambda item: item[0])
        evicted: list[str] = []
        current_count = len(running)
        for _ts, aid in candidates:
            if current_count < max_windows:
                break
            try:
                if self.graceful_close_cdp(aid):
                    evicted.append(aid)
                    current_count -= 1
            except Exception:
                pass
        return evicted

    def _invalidate_scan_cache(self) -> None:
        with self._lock:
            self._os_scan_ts = 0.0

    def _scan_os_profile_pids(self, force: bool = False) -> dict[str, set[int]]:
        """Discover main Edge/Chrome browser PIDs (and CDP ports) running with --user-data-dir under PROFILES_DIR."""
        now = time.monotonic()
        with self._lock:
            if not force and (now - self._os_scan_ts) < 2.0:
                return {k: set(v) for k, v in self._os_scan_cache.items()}

        found: dict[str, set[int]] = {}
        found_cdp: dict[str, int] = {}
        if os.name == "nt":
            ps_cmd = (
                "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe'\" "
                "| Where-Object { $_.CommandLine -and $_.CommandLine -notlike '*--type=*' -and $_.CommandLine -like '*--user-data-dir=*' } "
                "| Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"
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
                if raw:
                    items = json.loads(raw)
                    if isinstance(items, dict):
                        items = [items]
                    profiles_root = PROFILES_DIR.resolve()
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        pid = item.get("ProcessId")
                        cmdline = item.get("CommandLine") or ""
                        if not isinstance(pid, int):
                            continue
                        m = _USER_DATA_DIR_RE.search(cmdline)
                        if not m:
                            continue
                        dir_str = (m.group(1) or m.group(2) or "").strip()
                        if not dir_str:
                            continue
                        try:
                            p_dir = Path(dir_str).resolve()
                            if p_dir.parent == profiles_root:
                                found.setdefault(p_dir.name, set()).add(pid)
                                cm = _CDP_PORT_RE.search(cmdline)
                                if cm:
                                    found_cdp[p_dir.name] = int(cm.group(1))
                        except OSError:
                            continue
            except Exception:
                pass

        with self._lock:
            self._os_scan_cache = {k: set(v) for k, v in found.items()}
            self._os_cdp_cache = dict(found_cdp)
            self._os_scan_ts = time.monotonic()
        return found

    def running_cdp_ports(self, force: bool = False) -> dict[str, int]:
        """Return {account_id: cdp_port} for running profiles that have CDP enabled."""
        self._scan_os_profile_pids(force=force)
        ports: dict[str, int] = {}
        with self._lock:
            ports.update(self._os_cdp_cache)
            for aid, port in list(self._cdp_ports.items()):
                proc = self._procs.get(aid)
                if proc is not None and proc.poll() is None:
                    ports.setdefault(aid, port)
                elif aid not in self._os_cdp_cache:
                    self._cdp_ports.pop(aid, None)
        return ports

    def get_cdp_info(self, account_id: str, force: bool = False) -> dict[str, Any] | None:
        """Return live CDP info for a running profile with CDP enabled, or None."""
        pid_str = _validate_profile_id(account_id)
        port = self.running_cdp_ports(force=force).get(pid_str)
        if not port:
            return None
        ver = _query_cdp_version(port)
        return {
            "cdp_port": port,
            "cdp_http": f"http://127.0.0.1:{port}",
            "cdp_ws": str((ver or {}).get("webSocketDebuggerUrl") or ""),
            "browser": str((ver or {}).get("Browser") or ""),
            "ready": ver is not None,
        }

    def _find_profile_pids(self, account_id: str, force: bool = False) -> set[int]:
        pids: set[int] = set()
        with self._lock:
            proc = self._procs.get(account_id)
            if proc is not None:
                if proc.poll() is None:
                    pids.add(proc.pid)
                else:
                    self._procs.pop(account_id, None)
        os_map = self._scan_os_profile_pids(force=force)
        pids.update(os_map.get(account_id, set()))
        return pids

    def _resolve_proxy(self, account: dict[str, Any]) -> str:
        profile_id = str(account.get("proxy_profile_id") or "").strip()
        if profile_id:
            prof = self.store.get_proxy_profile(profile_id, include_raw_url=True)
            if prof and str(prof.get("proxy_url") or "").strip():
                return str(prof["proxy_url"]).strip()
        custom = (account.get("proxy_url") or "").strip()
        if custom:
            if custom.lower() == "direct":
                return ""
            return custom
        settings = self.store.get_settings()
        host = (settings.get("flclash_host") or "").strip()
        port = (settings.get("flclash_port") or "").strip()
        if host and port:
            return f"http://{host}:{port}"
        return ""

    def _prepare_effective_proxy(
        self,
        account: dict[str, Any],
        allow_direct_fallback: bool = False,
    ) -> tuple[str, bool]:
        """Resolve proxy and verify loopback port reachability before spawning a browser."""
        proxy = self._resolve_proxy(account)
        if not proxy:
            return "", False
        ok, host_port = probe_proxy_reachable(proxy)
        if ok:
            return proxy, False
        if allow_direct_fallback:
            return "", True
        raise ProxyUnreachableError(proxy, host_port or proxy)

    def is_running(self, account_id: str) -> bool:
        return bool(self._find_profile_pids(account_id))

    def check_login_health(self, account_id: str, timeout: float = 2.0) -> dict[str, Any]:
        """Zero-cookie login health check via localhost CDP `/json/list` page tab URL & title inspection.

        Never reads cookies, Login Data, Web Data, or any browser profile database.
        Always strips query strings & fragments before matching or returning URLs.
        """
        checked_at = time.time()
        if not self.is_running(account_id):
            return {
                "status": "not_running",
                "reason": "独立窗口未运行",
                "tabs_checked": 0,
                "matched_url": "",
                "matched_title": "",
                "checked_at": checked_at,
            }

        cdp_info = self.get_cdp_info(account_id)
        cdp_port = int((cdp_info or {}).get("cdp_port") or 0)
        if cdp_port <= 0:
            return {
                "status": "unknown",
                "reason": "独立窗口未开启调试接口，无法检测页面状态",
                "tabs_checked": 0,
                "matched_url": "",
                "matched_title": "",
                "checked_at": checked_at,
            }

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        list_url = f"http://127.0.0.1:{cdp_port}/json/list"
        try:
            req = urllib.request.Request(list_url, method="GET")
            with opener.open(req, timeout=max(0.5, float(timeout or 2.0))) as resp:
                raw_tabs = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception:
            return {
                "status": "unknown",
                "reason": "无法读取独立窗口页面列表，请稍后重试",
                "tabs_checked": 0,
                "matched_url": "",
                "matched_title": "",
                "checked_at": checked_at,
            }

        if not isinstance(raw_tabs, list):
            raw_tabs = []

        page_tabs = [t for t in raw_tabs if isinstance(t, dict) and str(t.get("type") or "") == "page"]
        if not page_tabs:
            return {
                "status": "unknown",
                "reason": "独立窗口当前没有可检测的网页标签",
                "tabs_checked": 0,
                "matched_url": "",
                "matched_title": "",
                "checked_at": checked_at,
            }

        login_url_markers = (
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
        login_title_markers = ("sign in", "log in", "登录", "验证您的身份")

        for tab in page_tabs:
            raw_url = str(tab.get("url") or "").strip()
            title = str(tab.get("title") or "").strip()
            parsed = urlparse(raw_url)
            # 严格剥离 query / fragment，杜绝 OAuth code/state/token 泄露
            clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed.scheme and parsed.netloc else parsed.path
            url_low = clean_url.lower()
            title_low = title.lower()
            if any(m in url_low for m in login_url_markers) or any(m in title_low for m in login_title_markers):
                return {
                    "status": "needs_login",
                    "reason": "检测到登录或身份验证页面，建议在独立窗口重新登录",
                    "tabs_checked": len(page_tabs),
                    "matched_url": clean_url,
                    "matched_title": title[:120],
                    "checked_at": checked_at,
                }

        return {
            "status": "healthy",
            "reason": f"已检测 {len(page_tabs)} 个页面，登录状态正常",
            "tabs_checked": len(page_tabs),
            "matched_url": "",
            "matched_title": "",
            "checked_at": checked_at,
        }

    def batch_check_login_health(
        self,
        account_ids: list[str],
        *,
        max_workers: int = 3,
        timeout: float = 5.0,
    ) -> list[dict[str, Any]]:
        """Run bounded-concurrency (<= 3) zero-cookie page-level health checks across isolated windows."""
        from concurrent.futures import ThreadPoolExecutor

        clean_ids = list(dict.fromkeys(str(aid).strip() for aid in (account_ids or []) if str(aid).strip()))
        if not clean_ids:
            return []

        workers = max(1, min(3, int(max_workers or 3), len(clean_ids)))
        per_window_timeout = max(0.5, min(5.0, float(timeout or 5.0)))

        def _check_one(aid: str) -> dict[str, Any]:
            try:
                res = self.check_login_health(aid, timeout=per_window_timeout)
            except Exception:
                res = {
                    "status": "unknown",
                    "reason": "健康检测异常，请稍后重试",
                    "tabs_checked": 0,
                    "matched_url": "",
                    "matched_title": "",
                    "checked_at": time.time(),
                }
            return {"account_id": aid, "url": str(res.get("matched_url") or ""), **res}

        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(_check_one, clean_ids))

    SAFE_CACHE_SUBDIRS: tuple[str, ...] = (
        "Default/Cache",
        "Default/Code Cache",
        "Default/GPUCache",
        "Default/GrShaderCache",
        "ShaderCache",
        "GraphiteDawnCache",
    )

    def clear_profile_cache(self, account_id: str) -> dict[str, Any]:
        """Safely delete strictly whitelisted temporary cache subdirectories without touching login state."""
        pid_str = _validate_profile_id(account_id)
        acc = self.store.get_account(pid_str)
        if not acc:
            raise KeyError("账号不存在")
        if self.is_running(pid_str):
            raise RuntimeError("请先关闭该独立窗口再清理缓存")

        profile_dir = Path(str(acc["profile_dir"])).resolve()
        freed_bytes = 0
        removed_dirs: list[str] = []

        if profile_dir.is_dir():
            for rel in self.SAFE_CACHE_SUBDIRS:
                candidate = (profile_dir / rel).resolve()
                try:
                    candidate.relative_to(profile_dir)
                except ValueError:
                    continue
                if candidate == profile_dir or candidate.is_symlink() or not candidate.is_dir():
                    continue
                dir_bytes = 0
                for p in candidate.rglob("*"):
                    if p.is_file() and not p.is_symlink():
                        try:
                            dir_bytes += p.stat().st_size
                        except OSError:
                            pass
                try:
                    shutil.rmtree(candidate)
                    freed_bytes += dir_bytes
                    removed_dirs.append(rel)
                except OSError:
                    pass

        after = _dir_size_mb(profile_dir)
        self._size_cache[account_id] = (time.monotonic(), after)
        return {
            "ok": True,
            "account_id": account_id,
            "freed_bytes": freed_bytes,
            "freed_mb": round(freed_bytes / (1024 * 1024), 2),
            "size_mb": after,
            "removed_dirs": removed_dirs,
        }

    def running_ids(self) -> list[str]:
        candidates: dict[str, set[int]] = {}
        with self._lock:
            dead = []
            for aid, proc in self._procs.items():
                if proc.poll() is None:
                    candidates.setdefault(aid, set()).add(proc.pid)
                else:
                    dead.append(aid)
            for aid in dead:
                self._procs.pop(aid, None)
        os_map = self._scan_os_profile_pids()
        for aid, pids in os_map.items():
            candidates.setdefault(aid, set()).update(pids)

        if os.name != "nt" or not candidates:
            return sorted(candidates.keys())

        # On Windows, Edge frequently leaves a 0-window background resident process after the user
        # closes the window. Only treat a profile as "running" if it has a real visible/minimized
        # window OR an active CDP debugging port.
        cdp_active = self.running_cdp_ports(force=False)
        alive: list[str] = []
        for aid, pids in candidates.items():
            if aid in cdp_active or _find_visible_windows(pids):
                alive.append(aid)
        return sorted(alive)

    def _build_args(
        self,
        account: dict[str, Any],
        mode: str = "normal",
        target_url: str | None = None,
        cdp_port: int | None = None,
        proxy_override: str | None = None,
    ) -> list[str]:
        browsers = detect_browsers()
        browser_key = account.get("browser", "edge")
        exe = browsers.get(browser_key) or browsers.get("edge") or browsers.get("chrome")
        if not exe:
            raise RuntimeError("未在系统中找到 Edge 或 Chrome 浏览器")

        profile_dir = PROFILES_DIR / account["id"]
        profile_dir.mkdir(parents=True, exist_ok=True)

        args = [
            exe,
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-mode",
        ]

        # Localhost-only CDP remote debugging (explicitly opt-in; NEVER used in start_official_login)
        if cdp_port is not None:
            args.append(f"--remote-debugging-port={cdp_port}")
            args.append("--remote-debugging-address=127.0.0.1")

        # Prevent Edge from auto-binding Windows Microsoft Account & apply safe memory-saving prefs
        if "msedge" in Path(exe).name.lower():
            _seed_edge_no_signin(profile_dir)
            if not self._find_profile_pids(account["id"], force=False):
                _apply_edge_memory_prefs(profile_dir)
            args.extend(_EDGE_NO_SIGNIN_FLAGS)

        raw_account_proxy = (account.get("proxy_url") or "").strip().lower()
        proxy = self._resolve_proxy(account) if proxy_override is None else proxy_override
        if proxy:
            args.append(f"--proxy-server={format_chromium_proxy_arg(proxy)}")
        elif raw_account_proxy == "direct":
            args.append("--no-proxy-server")

        if mode == "reauth":
            args.append("--new-window")
            explicit_url = (target_url or "").strip()
            acc_app_url = (account.get("app_url") or "").strip()
            if explicit_url:
                url = validate_browser_url(explicit_url)
            elif acc_app_url:
                url = validate_browser_url(acc_app_url)
            else:
                email_val = (account.get("email") or "").strip()
                if email_val.lower().endswith(("@gmail.com", "@googlemail.com")):
                    email_q = quote(email_val, safe="")
                    url = f"https://accounts.google.com/ServiceLogin?Email={email_q}&continue=https%3A%2F%2Fmyaccount.google.com%2F"
                else:
                    url = "about:blank"
            # "--" ends Chromium switch parsing so the URL can never be interpreted as a flag.
            args.extend(["--", url])
        elif mode == "app":
            url = validate_browser_url(target_url or account.get("app_url") or "https://mail.google.com")
            args.append(f"--app={url}")
        else:
            args.append("--new-window")
            url = validate_browser_url(target_url or account.get("app_url") or "https://mail.google.com")
            args.extend(["--", url])

        return args

    def launch(
        self,
        account_id: str,
        mode: str = "normal",
        target_url: str | None = None,
        enable_cdp: bool = False,
        allow_direct_fallback: bool = False,
        minimize: bool | None = None,
    ) -> dict[str, Any]:
        with self._get_account_lock(account_id):
            return self._launch_serialized(
                account_id,
                mode=mode,
                target_url=target_url,
                enable_cdp=enable_cdp,
                allow_direct_fallback=allow_direct_fallback,
                minimize=minimize,
            )

    def _launch_serialized(
        self,
        account_id: str,
        mode: str = "normal",
        target_url: str | None = None,
        enable_cdp: bool = False,
        allow_direct_fallback: bool = False,
        minimize: bool | None = None,
    ) -> dict[str, Any]:
        account = self.store.get_account(account_id)
        if not account:
            raise KeyError("账号不存在")
        if target_url:
            # Fail fast (before stopping/reusing any window) on URLs that could inject Chromium switches.
            target_url = validate_browser_url(target_url)

        proxy_str = redact_proxy_url(self._resolve_proxy(account)) or "直连"

        # ── CDP-enabled launch / reuse path ───────────────────────────────────
        if enable_cdp:
            should_minimize = True if minimize is None else bool(minimize)

            def _maybe_show_existing() -> None:
                if should_minimize or os.name != "nt":
                    return
                pids_now = self._find_profile_pids(account_id, force=True)
                hwnds_now = _find_visible_windows(pids_now)
                if hwnds_now:
                    _bring_window_to_front(hwnds_now[0])

            # Fast path: check cached CDP port directly via HTTP (<20ms) before doing a slow OS scan,
            # and do NOT steal focus unless the caller explicitly requested foreground visibility.
            cached_port = self._cdp_ports.get(account_id) or self._os_cdp_cache.get(account_id)
            if cached_port:
                ver = _query_cdp_version(cached_port, timeout=0.4)
                if ver is not None:
                    with self._lock:
                        self._cdp_ports[account_id] = int(cached_port)
                        self._last_active[account_id] = time.time()
                        proc = self._procs.get(account_id)
                        cached_pid = proc.pid if (proc is not None and proc.poll() is None) else 0
                    _maybe_show_existing()
                    return {
                        "account_id": account_id,
                        "pid": cached_pid,
                        "mode": mode,
                        "reused": True,
                        "proxy": proxy_str,
                        "profile_dir": str(PROFILES_DIR / account_id),
                        "cdp_port": int(cached_port),
                        "cdp_http": f"http://127.0.0.1:{cached_port}",
                        "cdp_ws": str(ver.get("webSocketDebuggerUrl") or ""),
                        "message": f"CDP / MCP 桥接已就绪 (127.0.0.1:{cached_port})",
                    }

            existing_cdp = self.get_cdp_info(account_id, force=True)
            if existing_cdp and existing_cdp.get("cdp_port") and existing_cdp.get("ready"):
                port = int(existing_cdp["cdp_port"])
                with self._lock:
                    self._cdp_ports[account_id] = port
                    self._last_active[account_id] = time.time()
                _maybe_show_existing()
                return {
                    "account_id": account_id,
                    "pid": next(iter(self._os_scan_cache.get(account_id, set())), 0),
                    "mode": mode,
                    "reused": True,
                    "proxy": proxy_str,
                    "profile_dir": str(PROFILES_DIR / account_id),
                    "cdp_port": port,
                    "cdp_http": existing_cdp["cdp_http"],
                    "cdp_ws": existing_cdp["cdp_ws"],
                    "message": f"CDP / MCP 桥接已就绪 (127.0.0.1:{port})",
                }

            # If profile is already running WITHOUT CDP, cleanly restart it so --remote-debugging-port takes effect
            existing_pids = self._find_profile_pids(account_id, force=True)
            if existing_pids:
                self.stop(account_id)
                time.sleep(0.35)
            else:
                self.enforce_max_active_windows(account_id)

            effective_proxy, proxy_fallback = self._prepare_effective_proxy(
                account, allow_direct_fallback=allow_direct_fallback
            )
            eff_proxy_str = redact_proxy_url(effective_proxy) or (
                "直连（本地代理不可达已降级）" if proxy_fallback else "直连"
            )
            used_ports = set(self.running_cdp_ports(force=False).values())
            cdp_port = _allocate_cdp_port(account_id, used_ports)
            try:
                args = self._build_args(
                    account,
                    mode=mode,
                    target_url=target_url,
                    cdp_port=cdp_port,
                    proxy_override=effective_proxy,
                )
                si = _make_minimized_startupinfo() if should_minimize else _make_visible_startupinfo()
                proc = _spawn_detached_browser(args, startupinfo=si)
            except Exception:
                _release_cdp_port_reservation(cdp_port)
                raise
            with self._lock:
                self._procs[account_id] = proc
                self._cdp_ports[account_id] = cdp_port
                self._last_active[account_id] = time.time()
            self._invalidate_scan_cache()
            self.store.touch_launched(account_id, mode=mode)

            cdp_ws = ""
            minimized_once = not should_minimize
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                if os.name == "nt" and not minimized_once:
                    pids_now = self._find_profile_pids(account_id, force=True)
                    hwnds_now = _find_visible_windows(pids_now)
                    if hwnds_now:
                        minimized_once = _minimize_windows(hwnds_now)
                ver = _query_cdp_version(cdp_port, timeout=0.5)
                if ver and ver.get("webSocketDebuggerUrl"):
                    cdp_ws = str(ver["webSocketDebuggerUrl"])
                    break
                time.sleep(0.25)

            if os.name == "nt" and should_minimize and not minimized_once:
                def _minimize_later(aid: str) -> None:
                    for _ in range(8):
                        time.sleep(0.25)
                        pids_now = self._find_profile_pids(aid, force=True)
                        hwnds_now = _find_visible_windows(pids_now)
                        if hwnds_now and _minimize_windows(hwnds_now):
                            return

                threading.Thread(target=_minimize_later, args=(account_id,), daemon=True).start()

            window_note = "窗口已最小化" if should_minimize else "窗口已前台显示"
            return {
                "account_id": account_id,
                "pid": proc.pid,
                "mode": mode,
                "reused": False,
                "minimized": should_minimize,
                "proxy": eff_proxy_str,
                "proxy_fallback": proxy_fallback,
                "profile_dir": str(PROFILES_DIR / account_id),
                "cdp_port": cdp_port,
                "cdp_http": f"http://127.0.0.1:{cdp_port}",
                "cdp_ws": cdp_ws,
                "message": f"CDP / MCP 桥接已就绪，{window_note} (127.0.0.1:{cdp_port})",
            }

        # ── Standard (non-CDP) launch / reuse path ────────────────────────────
        existing_pids = self._find_profile_pids(account_id, force=True)
        if existing_pids:
            visible_hwnds = _find_visible_windows(existing_pids)
            if not visible_hwnds:
                # Background/zombie Edge process with no visible window holding the profile lock:
                # terminate it first so a fresh visible window opens cleanly with up-to-date proxy.
                self.stop(account_id)
                time.sleep(0.3)
            elif mode == "normal" and not target_url:
                # Window is already open — try to restore & focus it; if Windows foreground lock
                # prevents background pythonw from focusing it, fall through to spawn --new-window.
                if _bring_window_to_front(visible_hwnds[0]):
                    with self._lock:
                        self._last_active[account_id] = time.time()
                    self.store.touch_launched(account_id, mode=mode)
                    return {
                        "account_id": account_id,
                        "pid": next(iter(existing_pids)),
                        "mode": mode,
                        "reused": True,
                        "proxy": proxy_str,
                        "profile_dir": str(PROFILES_DIR / account_id),
                        "message": "已将已打开的独立窗口置顶显示",
                    }
        else:
            self.enforce_max_active_windows(account_id)

        effective_proxy, proxy_fallback = self._prepare_effective_proxy(
            account, allow_direct_fallback=allow_direct_fallback
        )
        eff_proxy_str = redact_proxy_url(effective_proxy) or (
            "直连（本地代理不可达已降级）" if proxy_fallback else "直连"
        )
        args = self._build_args(account, mode=mode, target_url=target_url, proxy_override=effective_proxy)
        proc = _spawn_detached_browser(args, startupinfo=_make_visible_startupinfo())

        with self._lock:
            self._procs[account_id] = proc
            self._last_active[account_id] = time.time()
        self._invalidate_scan_cache()
        self.store.touch_launched(account_id, mode=mode)

        return {
            "account_id": account_id,
            "pid": proc.pid,
            "mode": mode,
            "reused": False,
            "proxy": eff_proxy_str,
            "proxy_fallback": proxy_fallback,
            "profile_dir": str(PROFILES_DIR / account_id),
            "message": f"已启动独立浏览器窗口（代理: {eff_proxy_str}）",
        }

    def graceful_close_cdp(self, account_id: str, timeout: float = 4.0) -> bool:
        """Gracefully close an isolated browser window via WM_CLOSE/SIGTERM so cookies flush cleanly."""
        pid_str = _validate_profile_id(account_id)
        pids = self._find_profile_pids(pid_str, force=True)
        if not pids:
            with self._lock:
                self._procs.pop(pid_str, None)
                self._cdp_ports.pop(pid_str, None)
            return False

        if sys.platform == "win32":
            hwnds = _find_visible_windows(pids)
            if not hwnds:
                return False
            user32 = ctypes.windll.user32
            WM_CLOSE = 0x0010
            for hwnd in hwnds:
                try:
                    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                except Exception:
                    pass
        else:
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass

        deadline = time.monotonic() + max(0.5, float(timeout))
        while time.monotonic() < deadline:
            time.sleep(0.25)
            if not self._find_profile_pids(pid_str, force=True):
                with self._lock:
                    self._procs.pop(pid_str, None)
                    released_port = self._cdp_ports.pop(pid_str, None)
                _release_cdp_port_reservation(released_port)
                self._invalidate_scan_cache()
                return True
        return False

    def graceful_stop(self, account_id: str, timeout: float = 5.0) -> dict[str, Any]:
        """Gracefully close a running browser so cookies/session flush to disk, falling back to stop()."""
        pid_str = _validate_profile_id(account_id)
        if not self._find_profile_pids(pid_str, force=True):
            return {"ok": True, "stopped": False, "graceful": True, "account_id": pid_str}
        if self.graceful_close_cdp(pid_str, timeout=timeout):
            return {"ok": True, "stopped": True, "graceful": True, "account_id": pid_str}
        res = self.stop(pid_str)
        return {
            "ok": bool(res.get("ok", True)),
            "stopped": bool(res.get("stopped", False)),
            "graceful": False,
            "account_id": pid_str,
        }

    def stop(self, account_id: str) -> dict[str, Any]:
        """Cleanly terminate any running isolated browser process(es) for account_id."""
        pid_str = _validate_profile_id(account_id)
        target_pids: set[int] = set()
        with self._lock:
            proc = self._procs.pop(pid_str, None)
            released_port = self._cdp_ports.pop(pid_str, None)
        _release_cdp_port_reservation(released_port)
        if proc is not None and proc.poll() is None:
            target_pids.add(proc.pid)

        os_pids = self._scan_os_profile_pids(force=True).get(pid_str, set())
        target_pids.update(os_pids)

        if not target_pids:
            return {"ok": True, "stopped": False, "account_id": pid_str}

        if sys.platform != "win32":
            for pid in target_pids:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            if proc is not None:
                try:
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            self._invalidate_scan_cache()
            return {"ok": True, "stopped": True, "account_id": pid_str}

        for pid in target_pids:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T"],
                    capture_output=True,
                    timeout=3,
                    creationflags=_CREATE_NO_WINDOW,
                )
            except Exception:
                pass

        if proc is not None:
            try:
                proc.wait(timeout=2)
            except Exception:
                pass

        # Verify if any remain and force-kill if still alive
        remaining = self._scan_os_profile_pids(force=True).get(pid_str, set())
        if proc is not None and proc.poll() is None:
            remaining.add(proc.pid)
        for pid in remaining:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    timeout=3,
                    creationflags=_CREATE_NO_WINDOW,
                )
            except Exception:
                pass
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass

        self._invalidate_scan_cache()
        return {"ok": True, "stopped": True, "account_id": pid_str}

    def create_desktop_shortcut(self, account_id: str, app_mode: bool = False) -> str:
        """Create a .lnk shortcut on Windows Desktop for 1-click launching this isolated account."""
        if sys.platform != "win32":
            raise RuntimeError("桌面快捷方式目前仅支持 Windows")
        account = self.store.get_account(account_id)
        if not account:
            raise KeyError("账号不存在")

        resolved_proxy = self._resolve_proxy(account)
        safe_proxy = _strip_proxy_credentials(resolved_proxy) if resolved_proxy else ""
        args = self._build_args(
            account,
            mode="app" if app_mode else "normal",
            proxy_override=safe_proxy,
        )
        exe = args[0]
        arg_str = subprocess.list2cmdline(args[1:])

        desktop = Path(os.path.expandvars(r"%USERPROFILE%\Desktop"))
        safe_label = "".join(c if c not in r'\/:*?"<>|' else "_" for c in account["label"]).strip() or account["id"]
        lnk_path = desktop / f"Handoff - {safe_label}.lnk"

        ps_script = build_shortcut_ps_script(
            lnk_path=str(lnk_path),
            target_path=exe,
            arguments=arg_str,
            working_directory=str(BASE_DIR),
            description=f"Handoff Isolated Profile: {account['email']}",
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=_CREATE_NO_WINDOW,
        )
        if res.returncode != 0:
            raise RuntimeError(f"创建桌面快捷方式失败: {redact_proxy_url(res.stderr.strip())}")
        return str(lnk_path)

    def profile_size_mb(self, account_id: str, force: bool = False) -> float:
        now = time.monotonic()
        if not force:
            cached = self._size_cache.get(account_id)
            if cached is not None and (now - cached[0]) < 60.0:
                return cached[1]
        mb = _dir_size_mb(PROFILES_DIR / account_id)
        self._size_cache[account_id] = (now, mb)
        return mb

    def delete_profile_dir(self, account_id: str) -> None:
        pid_str = _validate_profile_id(account_id)
        self.stop(pid_str)
        self._size_cache.pop(pid_str, None)
        profile_dir = PROFILES_DIR / pid_str
        if profile_dir.exists():
            shutil.rmtree(profile_dir, ignore_errors=True)

    # ── Official Google Login Onboarding (zero form, auto-detect) ───────────

    def start_official_login(
        self,
        browser: str = "edge",
        proxy_url: str = "",
        start_url: str = "",
        allow_direct_fallback: bool = False,
    ) -> dict[str, Any]:
        """Create an isolated profile dir and open pure stock Edge/Chrome to the chosen login URL."""
        target = validate_browser_url(start_url, allow_empty=True) or "about:blank"
        validated_proxy = validate_proxy_url(proxy_url)
        browsers = detect_browsers()
        exe = browsers.get(browser) or browsers.get("edge") or browsers.get("chrome")
        if not exe:
            raise RuntimeError("未在系统中找到 Edge 或 Chrome 浏览器")

        profile_id = uuid.uuid4().hex[:12]
        fake_acc = {"id": profile_id, "browser": browser, "proxy_url": validated_proxy}
        proxy, proxy_fallback = self._prepare_effective_proxy(
            fake_acc, allow_direct_fallback=allow_direct_fallback
        )

        profile_dir = PROFILES_DIR / profile_id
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
        if proxy:
            args.append(f"--proxy-server={format_chromium_proxy_arg(proxy)}")
        elif validated_proxy == "direct":
            args.append("--no-proxy-server")

        args.extend(["--", target])

        proc = _spawn_detached_browser(args, startupinfo=_make_visible_startupinfo())
        with self._lock:
            self._procs[profile_id] = proc
        self._invalidate_scan_cache()

        return {
            "profile_id": profile_id,
            "browser": "chrome" if "chrome" in Path(exe).name.lower() else "edge",
            "proxy": redact_proxy_url(proxy) or ("直连（本地代理不可达已降级）" if proxy_fallback else "直连"),
            "proxy_fallback": proxy_fallback,
            "pid": proc.pid,
        }

    def detect_signed_in_account(self, profile_id: str) -> dict[str, Any]:
        """Inspect isolated profile's Preferences, Local State & History (read-only copy) to auto-detect signed-in Google email."""
        pid_str = _validate_profile_id(profile_id)
        profile_dir = PROFILES_DIR / pid_str
        default_dir = profile_dir / "Default"
        email = ""
        name = ""
        reached_signed_in_page = False

        # 1. Check Chromium/Chrome/Edge Preferences -> account_info & signin/google fields
        prefs_path = default_dir / "Preferences"
        if prefs_path.exists():
            try:
                prefs = json.loads(prefs_path.read_text(encoding="utf-8", errors="ignore"))
                for info in prefs.get("account_info", []) or []:
                    if isinstance(info, dict) and info.get("email"):
                        cand = str(info["email"]).strip()
                        if _EMAIL_RE.fullmatch(cand):
                            email = cand
                            name = str(info.get("full_name") or info.get("given_name") or "").strip()
                            break
                if not email:
                    for cand in (
                        (prefs.get("google") or {}).get("services", {}).get("username"),
                        (prefs.get("signin") or {}).get("allowed_username"),
                    ):
                        if isinstance(cand, str) and _EMAIL_RE.fullmatch(cand.strip()):
                            email = cand.strip()
                            break
            except Exception:
                pass

        # 2. Check Local State -> profile.info_cache.Default
        local_state_path = profile_dir / "Local State"
        if not email and local_state_path.exists():
            try:
                state = json.loads(local_state_path.read_text(encoding="utf-8", errors="ignore"))
                info_cache = (state.get("profile") or {}).get("info_cache") or {}
                default_info = info_cache.get("Default") or {}
                cand = str(default_info.get("user_name") or "").strip()
                if _EMAIL_RE.fullmatch(cand):
                    email = cand
                    name = name or str(default_info.get("gaia_name") or default_info.get("name") or "").strip()
            except Exception:
                pass

        # 3. Check History SQLite (copy DB + WAL/SHM to temp dir to see live uncommitted writes without locking)
        history_path = default_dir / "History"
        if history_path.exists():
            try:
                with tempfile.TemporaryDirectory(prefix=f"ghub_hist_{pid_str}_") as tmp_dir:
                    tmp_hist = Path(tmp_dir) / "History"
                    shutil.copy2(history_path, tmp_hist)
                    for suffix in ("-wal", "-shm"):
                        sidecar = default_dir / f"History{suffix}"
                        if sidecar.exists():
                            try:
                                shutil.copy2(sidecar, Path(tmp_dir) / f"History{suffix}")
                            except OSError:
                                pass

                    conn = sqlite3.connect(str(tmp_hist), timeout=3)
                    try:
                        rows = conn.execute(
                            "SELECT url, title FROM urls WHERE url LIKE '%google.com%' OR url LIKE '%gmail.com%' "
                            "ORDER BY last_visit_time DESC LIMIT 60"
                        ).fetchall()
                        for url, title in rows:
                            url_str = (url or "").lower()
                            title_str = title or ""
                            is_gmail = "mail.google.com" in url_str and "servicelogin" not in url_str
                            is_myaccount = "myaccount.google.com" in url_str and "signin" not in url_str and "servicelogin" not in url_str
                            if is_gmail or is_myaccount:
                                reached_signed_in_page = True
                                if not email:
                                    m = _EMAIL_RE.search(title_str)
                                    if m:
                                        email = m.group(1)
                                        break
                    finally:
                        conn.close()
            except Exception:
                pass

        cookies_path = default_dir / "Network" / "Cookies"
        if not cookies_path.exists():
            cookies_path = default_dir / "Cookies"
        cookies_size = 0
        if cookies_path.exists():
            try:
                cookies_size = cookies_path.stat().st_size
                wal = cookies_path.parent / f"{cookies_path.name}-wal"
                if wal.exists():
                    cookies_size += wal.stat().st_size
            except OSError:
                pass
        has_session = reached_signed_in_page or cookies_size > 20_000

        return {
            "profile_id": pid_str,
            "detected": bool(email),
            "email": email,
            "name": name or (email.split("@")[0] if email else ""),
            "has_session": has_session,
            "running": self.is_running(pid_str),
        }
