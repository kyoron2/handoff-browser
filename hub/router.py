"""Windows HKCU OAuth Default Browser Router & Tkinter Account Picker for Google Account Hub."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

if sys.platform == "win32":
    import winreg
else:
    winreg = None  # type: ignore[assignment]

# Ensure project root is importable when invoked directly as `pythonw.exe hub/router.py "%1"`
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from hub.launcher import BrowserLauncher, _make_visible_startupinfo, detect_browsers
from hub.store import BASE_DIR, DEFAULT_SETTINGS, VaultStore

PROG_ID = "GoogleAccountHubURL"
APP_KEY_NAME = "GoogleAccountHub"
APP_DISPLAY_NAME = "Handoff"
CAPABILITIES_PATH = rf"Software\Clients\StartMenuInternet\{APP_KEY_NAME}\Capabilities"

SAMPLE_OAUTH_TEST_URL = (
    "https://accounts.google.com/ServiceLogin"
    "?continue=https%3A%2F%2Fmyaccount.google.com%2F"
)


def _find_pythonw() -> str:
    venv_pyw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pyw.exists():
        return str(venv_pyw)
    sib_pyw = Path(sys.executable).with_name("pythonw.exe")
    if sib_pyw.exists():
        return str(sib_pyw)
    return sys.executable


def _router_command(frozen: bool | None = None, executable: str | None = None) -> str:
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if is_frozen:
        exe = str(Path(executable if executable is not None else sys.executable).resolve())
        return f'"{exe}" --route-url "%1"'
    pyw = _find_pythonw()
    script = BASE_DIR / "hub" / "router.py"
    return f'"{pyw}" "{script}" "%1"'


def _delete_key_tree(hive: int, subkey: str) -> None:
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            while True:
                try:
                    child = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_key_tree(hive, rf"{subkey}\{child}")
        winreg.DeleteKey(hive, subkey)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def is_router_registered() -> bool:
    """Return True if GoogleAccountHubURL and RegisteredApplications are registered under HKCU."""
    if os.name != "nt":
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROG_ID}\shell\open\command") as k1:
            cmd, _ = winreg.QueryValueEx(k1, None)
            if not cmd:
                return False
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\RegisteredApplications") as k2:
            val, _ = winreg.QueryValueEx(k2, APP_KEY_NAME)
            return bool(val)
    except OSError:
        return False


def open_windows_default_apps() -> None:
    """Open Windows Default Apps settings page so user can pick Google Account Hub Router."""
    if os.name == "nt":
        os.startfile("ms-settings:defaultapps")  # type: ignore[attr-defined]


def register_as_browser(open_settings: bool = False) -> dict[str, Any]:
    """Register Google Account Hub as a Windows HTTP/HTTPS browser option under HKCU (no admin required)."""
    if os.name != "nt":
        raise RuntimeError("OAuth 默认浏览器路由仅支持 Windows")

    cmd = _router_command()

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROG_ID}") as k:
        winreg.SetValueEx(k, None, 0, winreg.REG_SZ, APP_DISPLAY_NAME)
        winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROG_ID}\shell\open\command") as k:
        winreg.SetValueEx(k, None, 0, winreg.REG_SZ, cmd)

    client_root = rf"Software\Clients\StartMenuInternet\{APP_KEY_NAME}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, client_root) as k:
        winreg.SetValueEx(k, None, 0, winreg.REG_SZ, APP_DISPLAY_NAME)

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{client_root}\shell\open\command") as k:
        winreg.SetValueEx(k, None, 0, winreg.REG_SZ, cmd)

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CAPABILITIES_PATH) as k:
        winreg.SetValueEx(k, "ApplicationName", 0, winreg.REG_SZ, APP_DISPLAY_NAME)
        winreg.SetValueEx(
            k,
            "ApplicationDescription",
            0,
            winreg.REG_SZ,
            "Route Google OAuth URLs to isolated local profiles; pass normal URLs to your everyday browser.",
        )

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{CAPABILITIES_PATH}\URLAssociations") as k:
        winreg.SetValueEx(k, "http", 0, winreg.REG_SZ, PROG_ID)
        winreg.SetValueEx(k, "https", 0, winreg.REG_SZ, PROG_ID)

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\RegisteredApplications") as k:
        winreg.SetValueEx(k, APP_KEY_NAME, 0, winreg.REG_SZ, CAPABILITIES_PATH)

    opened = False
    if open_settings:
        try:
            open_windows_default_apps()
            opened = True
        except Exception:
            opened = False

    return {
        "ok": True,
        "router_registered": True,
        "opened_settings": opened,
        "command": cmd,
        "message": "已注册为 Windows 系统浏览器选项，可在默认应用中选择 Google Account Hub Router",
    }


def unregister_as_browser() -> dict[str, Any]:
    """Remove all HKCU browser registration entries created by Google Account Hub."""
    if os.name == "nt":
        _delete_key_tree(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROG_ID}")
        _delete_key_tree(winreg.HKEY_CURRENT_USER, rf"Software\Clients\StartMenuInternet\{APP_KEY_NAME}")
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\RegisteredApplications",
                0,
                winreg.KEY_SET_VALUE,
            ) as k:
                winreg.DeleteValue(k, APP_KEY_NAME)
        except OSError:
            pass
    return {
        "ok": True,
        "router_registered": False,
        "message": "已取消系统浏览器注册",
    }


def url_matches_patterns(url: str, patterns_text: str) -> bool:
    """Return True if url matches any non-empty, non-comment pattern line (case-insensitive)."""
    target = (url or "").strip().lower()
    if not target:
        return False
    for raw_line in (patterns_text or "").splitlines():
        pat = raw_line.strip()
        if not pat or pat.startswith("#"):
            continue
        if pat.lower() in target:
            return True
    return False


def open_in_fallback_browser(url: str, fallback: str = "edge") -> dict[str, Any]:
    """Open a normal URL directly in stock Edge or Chrome (NO --user-data-dir)."""
    browsers = detect_browsers()
    key = "chrome" if (fallback or "").strip().lower() == "chrome" else "edge"
    exe = browsers.get(key) or browsers.get("edge") or browsers.get("chrome")
    if not exe:
        raise RuntimeError("未在系统中找到 Edge 或 Chrome 浏览器")

    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        [exe, url],
        creationflags=creationflags,
        startupinfo=_make_visible_startupinfo(),
        close_fds=True,
    )
    return {"ok": True, "browser": key, "pid": proc.pid, "url": url}


def launch_test_picker(url: str = "") -> dict[str, Any]:
    """Spawn a detached router picker popup process so the Web UI can preview it non-blockingly."""
    test_url = (url or "").strip() or SAMPLE_OAUTH_TEST_URL
    if getattr(sys, "frozen", False):
        cmd = [str(Path(sys.executable).resolve()), "--route-url", test_url, "--test"]
    else:
        pyw = _find_pythonw()
        script = str(BASE_DIR / "hub" / "router.py")
        cmd = [pyw, script, test_url, "--test"]
    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        cmd,
        creationflags=creationflags,
        startupinfo=_make_visible_startupinfo(),
        close_fds=True,
    )
    return {
        "ok": True,
        "pid": proc.pid,
        "url": test_url,
        "message": "已弹出 OAuth 选号浮窗（按 1-9 选择账号，按 0 或 Esc 放行默认浏览器）",
    }


def show_picker_popup(url: str, store: VaultStore, launcher: BrowserLauncher) -> None:
    """Display a sleek topmost Tkinter account picker for OAuth URLs."""
    import tkinter as tk

    settings = store.get_settings()
    fallback = settings.get("router_fallback_browser", "edge")
    accounts = store.list_accounts()

    parsed = urlparse(url)
    host = parsed.netloc or "accounts.google.com"
    qs = parse_qs(parsed.query)
    redirect_uri = (qs.get("redirect_uri") or [""])[0]

    bg = "#0f172a"
    surface = "#1e293b"
    surface_hover = "#334155"
    border = "#334155"
    text_primary = "#f8fafc"
    text_muted = "#94a3b8"
    accent = "#38bdf8"
    hot_fg = "#4ade80"

    root = tk.Tk()
    root.title("Handoff — 账号路由选择")
    root.configure(bg=bg)
    root.attributes("-topmost", True)
    root.resizable(False, False)

    width = 480
    base_h = 195 + (24 if redirect_uri else 0)
    row_h = 54
    visible_accounts = accounts[:9]
    height = min(660, base_h + max(1, len(visible_accounts)) * row_h)

    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    x = max(20, (sw - width) // 2)
    y = max(20, (sh - height) // 2)
    root.geometry(f"{width}x{height}+{x}+{y}")

    def _choose_account(acc_id: str) -> None:
        root.destroy()
        launcher.launch(acc_id, mode="normal", target_url=url)

    def _choose_fallback(_event: Any = None) -> None:
        root.destroy()
        open_in_fallback_browser(url, fallback=fallback)

    container = tk.Frame(root, bg=bg, padx=20, pady=18)
    container.pack(fill="both", expand=True)

    tk.Label(
        container,
        text="Handoff — 账号路由选择",
        font=("Segoe UI", 13, "bold"),
        fg=text_primary,
        bg=bg,
        anchor="w",
    ).pack(fill="x")

    tk.Label(
        container,
        text=f"拦截到登录请求: {host}",
        font=("Segoe UI", 9),
        fg=accent,
        bg=bg,
        anchor="w",
        pady=2,
    ).pack(fill="x")

    if redirect_uri:
        short_cb = redirect_uri if len(redirect_uri) <= 58 else redirect_uri[:55] + "..."
        tk.Label(
            container,
            text=f"回调目标: {short_cb}",
            font=("Consolas", 8),
            fg=text_muted,
            bg=bg,
            anchor="w",
            pady=2,
        ).pack(fill="x")

    tk.Frame(container, bg=border, height=1).pack(fill="x", pady=(10, 12))

    if not visible_accounts:
        tk.Label(
            container,
            text="暂无已保存的独立账号，请先在 Handoff 中添加。",
            font=("Segoe UI", 9),
            fg=text_muted,
            bg=bg,
            pady=14,
        ).pack(fill="x")
    else:
        for idx, acc in enumerate(visible_accounts, start=1):
            label = str(acc.get("label") or "").strip()
            email = str(acc.get("email") or "").strip()
            name_part = label if (not email or label == email) else f"{label}   ({email})"
            tags = acc.get("tags") or []
            suffix_parts = []
            if acc.get("pinned"):
                suffix_parts.append("★ 置顶")
            if tags:
                suffix_parts.append(" / ".join(str(t) for t in tags[:2]))
            suffix = f"   · {' · '.join(suffix_parts)}" if suffix_parts else ""
            btn_text = f"[{idx}]  {name_part}{suffix}"
            btn = tk.Button(
                container,
                text=btn_text,
                font=("Segoe UI", 10),
                fg=hot_fg if acc.get("pinned") else text_primary,
                bg=surface,
                activebackground=surface_hover,
                activeforeground=text_primary,
                relief="flat",
                bd=0,
                anchor="w",
                padx=14,
                pady=10,
                cursor="hand2",
                command=lambda aid=acc["id"]: _choose_account(aid),
            )
            btn.pack(fill="x", pady=(0, 8))
            root.bind(str(idx), lambda _e, aid=acc["id"]: _choose_account(aid))

    fb_name = "Chrome" if fallback == "chrome" else "Edge"
    fb_btn = tk.Button(
        container,
        text=f"[0]  用普通默认浏览器 ({fb_name}) 打开   [Esc]",
        font=("Segoe UI", 9),
        fg=text_muted,
        bg=bg,
        activebackground=surface,
        activeforeground=text_primary,
        relief="solid",
        bd=1,
        highlightbackground=border,
        padx=12,
        pady=8,
        cursor="hand2",
        command=_choose_fallback,
    )
    fb_btn.pack(fill="x", pady=(8, 0))

    root.bind("0", _choose_fallback)
    root.bind("<Escape>", _choose_fallback)
    root.focus_force()
    root.mainloop()


def route_url(url: str, force_picker: bool = False) -> dict[str, Any]:
    """Route a URL either to the OAuth account picker or straight to the everyday fallback browser."""
    store = VaultStore()
    launcher = BrowserLauncher(store)
    settings = store.get_settings()
    patterns = settings.get("router_patterns", DEFAULT_SETTINGS["router_patterns"])
    fallback = settings.get("router_fallback_browser", "edge")

    if force_picker or url_matches_patterns(url, patterns):
        show_picker_popup(url, store, launcher)
        return {"ok": True, "routed": "picker", "url": url}

    return open_in_fallback_browser(url, fallback=fallback)


if __name__ == "__main__":
    argv = sys.argv[1:]
    force_test = "--test" in argv
    urls = [a for a in argv if not a.startswith("--")]
    target_url = urls[0] if urls else (SAMPLE_OAUTH_TEST_URL if force_test else "")
    if target_url:
        route_url(target_url, force_picker=force_test)
