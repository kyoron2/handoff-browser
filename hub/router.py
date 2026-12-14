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

from hub.launcher import BrowserLauncher, _make_visible_startupinfo, detect_browsers, validate_browser_url
from hub.store import BASE_DIR, DEFAULT_SETTINGS, RESOURCE_DIR, VaultStore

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
    safe_url = validate_browser_url(url)
    browsers = detect_browsers()
    key = "chrome" if (fallback or "").strip().lower() == "chrome" else "edge"
    exe = browsers.get(key) or browsers.get("edge") or browsers.get("chrome")
    if not exe:
        raise RuntimeError("未在系统中找到 Edge 或 Chrome 浏览器")

    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        [exe, "--", safe_url],
        creationflags=creationflags,
        startupinfo=_make_visible_startupinfo(),
        close_fds=True,
    )
    return {"ok": True, "browser": key, "pid": proc.pid, "url": safe_url}


def launch_test_picker(url: str = "") -> dict[str, Any]:
    """Spawn a detached router picker popup process so the Web UI can preview it non-blockingly."""
    test_url = validate_browser_url((url or "").strip() or SAMPLE_OAUTH_TEST_URL)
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
        "message": "已弹出 OAuth 选号浮窗（按 1-9 选择独立窗口，按 0 放行默认浏览器，Esc 取消）",
    }


def _enable_dpi_awareness() -> None:
    """Enable per-monitor / system DPI awareness on Windows so the picker renders crisply."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# Curated 8-color avatar palette (kept in sync with web/app.js AVATAR_PALETTE)
AVATAR_PALETTE: tuple[str, ...] = (
    "#5b6ad0",  # Indigo
    "#10b981",  # Emerald
    "#8b5cf6",  # Violet
    "#e69138",  # Amber
    "#e15b78",  # Rose
    "#0d9488",  # Teal
    "#0284c7",  # Sky
    "#4f6d9a",  # Slate Blue
)

_DEFAULT_ACCOUNT_COLORS = frozenset({"", "#2563eb", "#1677ff", "#3b82f6"})

# Material 3 Bento Light palette (kept in sync with web/styles.css light theme)
PICKER_THEME: dict[str, str] = {
    "outer_border": "#d6dce5",
    "canvas": "#eef1f5",
    "surface": "#ffffff",
    "subtle": "#f3f5f8",
    "divider": "#e2e8f0",
    "card_bg": "#ffffff",
    "card_hover": "#f7faff",
    "card_selected": "#edf5ff",
    "card_border": "#e2e8f0",
    "card_border_hover": "#bfdbfe",
    "card_border_sel": "#1677ff",
    "brand_bg": "#141923",
    "text_primary": "#141923",
    "text_secondary": "#4a5568",
    "text_muted": "#718096",
    "accent": "#1677ff",
    "accent_soft": "#ebf3ff",
    "accent_soft_sel": "#dbeafe",
    "pin_bg": "#fef3c7",
    "pin_fg": "#d97706",
    "kbd_bg": "#f3f5f8",
    "kbd_fg": "#4a5568",
    "kbd_hover_bg": "#e0edff",
    "kbd_hover_fg": "#1677ff",
    "kbd_sel_bg": "#1677ff",
    "kbd_sel_fg": "#ffffff",
    "danger_bg": "#fee2e2",
    "danger_border": "#fca5a5",
    "danger_fg": "#dc2626",
}


def _is_default_account_color(color: str | None) -> bool:
    return str(color or "").strip().lower() in _DEFAULT_ACCOUNT_COLORS


def _fnv1a_32(seed: str) -> int:
    h = 2166136261
    for ch in seed:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def _build_avatar_color_map(accounts: list[dict[str, Any]]) -> dict[str, str]:
    """Assign stable, collision-minimized 8-color avatar hues matching web/app.js."""
    color_map: dict[str, str] = {}
    used: set[str] = set()
    ordered = sorted(accounts or [], key=lambda a: str(a.get("id") or ""))
    for acc in ordered:
        acc_id = str(acc.get("id") or "")
        raw_color = str(acc.get("color") or "").strip()
        if not _is_default_account_color(raw_color):
            color_map[acc_id] = raw_color
            continue
        seed = str(acc.get("id") or acc.get("label") or acc.get("email") or "handoff")
        idx = _fnv1a_32(seed) % len(AVATAR_PALETTE)
        for step in range(len(AVATAR_PALETTE)):
            candidate = AVATAR_PALETTE[(idx + step) % len(AVATAR_PALETTE)]
            if candidate not in used:
                idx = (idx + step) % len(AVATAR_PALETTE)
                break
        chosen = AVATAR_PALETTE[idx]
        used.add(chosen)
        color_map[acc_id] = chosen
    return color_map


def _resolve_avatar_color(acc: dict[str, Any], color_map: dict[str, str] | None = None) -> str:
    acc_id = str(acc.get("id") or "")
    if color_map and acc_id in color_map:
        return color_map[acc_id]
    raw_color = str(acc.get("color") or "").strip()
    if not _is_default_account_color(raw_color):
        return raw_color
    seed = str(acc.get("id") or acc.get("label") or acc.get("email") or "handoff")
    return AVATAR_PALETTE[_fnv1a_32(seed) % len(AVATAR_PALETTE)]


def _resolve_picker_icon_path() -> Path | None:
    """Resolve web/app.ico preferring PyInstaller RESOURCE_DIR with BASE_DIR fallback."""
    for root_dir in (RESOURCE_DIR, BASE_DIR):
        candidate = Path(root_dir) / "web" / "app.ico"
        if candidate.exists():
            return candidate
    return None


def _apply_windows_rounded_corners(root: Any) -> None:
    """Request Windows 11 DWM rounded window corners when available (best-effort)."""
    if os.name != "nt":
        return
    try:
        import ctypes

        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        dwmwa_window_corner_preference = 33
        dwmwcp_round = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd,
            dwmwa_window_corner_preference,
            ctypes.byref(dwmwcp_round),
            ctypes.sizeof(dwmwcp_round),
        )
    except Exception:
        pass


def _parse_url_preview(url: str) -> tuple[str, str]:
    """Extract (host, concise_detail) for the picker URL preview capsule."""
    parsed = urlparse(url)
    host = parsed.netloc or "accounts.google.com"
    qs = parse_qs(parsed.query)
    redirect_uri = (qs.get("redirect_uri") or [""])[0]
    if redirect_uri:
        detail = f"回调: {redirect_uri}"
    else:
        path = parsed.path or "/"
        detail = f"{path}?{parsed.query}" if parsed.query else path
    if len(detail) > 56:
        detail = detail[:53] + "..."
    return host, detail


def _bind_drag_widgets(widgets: list[Any], on_start: Any, on_drag: Any) -> None:
    for w in widgets:
        w.bind("<ButtonPress-1>", on_start)
        w.bind("<B1-Motion>", on_drag)


def _draw_rounded_badge(
    parent: Any,
    size: int,
    bg_parent: str,
    fill_color: str,
    text: str,
    text_color: str = "#ffffff",
    font_size: int = 12,
    radius: int = 10,
) -> Any:
    """Draw a crisp rounded-square badge using a Tkinter Canvas."""
    import tkinter as tk

    cv = tk.Canvas(parent, width=size, height=size, bg=bg_parent, highlightthickness=0, bd=0)
    r = min(radius, size // 2)
    x0, y0, x1, y1 = 1, 1, size - 1, size - 1
    cv.create_arc(x0, y0, x0 + 2 * r, y0 + 2 * r, start=90, extent=90, fill=fill_color, outline=fill_color)
    cv.create_arc(x1 - 2 * r, y0, x1, y0 + 2 * r, start=0, extent=90, fill=fill_color, outline=fill_color)
    cv.create_arc(x0, y1 - 2 * r, x0 + 2 * r, y1, start=180, extent=90, fill=fill_color, outline=fill_color)
    cv.create_arc(x1 - 2 * r, y1 - 2 * r, x1, y1, start=270, extent=90, fill=fill_color, outline=fill_color)
    cv.create_rectangle(x0 + r, y0, x1 - r, y1, fill=fill_color, outline=fill_color)
    cv.create_rectangle(x0, y0 + r, x1, y1 - r, fill=fill_color, outline=fill_color)
    cv.create_text(size / 2, size / 2, text=text, fill=text_color, font=("Segoe UI", font_size, "bold"))
    return cv


def _build_picker_header(
    parent: Any,
    url: str,
    on_start_drag: Any,
    on_drag: Any,
    on_close: Any,
) -> Any:
    """Build the draggable Bento header and URL preview capsule."""
    import tkinter as tk

    t = PICKER_THEME
    host, detail = _parse_url_preview(url)

    header = tk.Frame(parent, bg=t["canvas"], padx=18, pady=14)
    header.pack(fill="x")

    top_row = tk.Frame(header, bg=t["canvas"])
    top_row.pack(fill="x")

    brand_badge = _draw_rounded_badge(
        top_row, 34, t["canvas"], t["brand_bg"], "H", "#ffffff", font_size=13, radius=10
    )
    brand_badge.pack(side="left", padx=(0, 12))

    title_box = tk.Frame(top_row, bg=t["canvas"])
    title_box.pack(side="left", fill="x", expand=True)

    title_lbl = tk.Label(
        title_box,
        text="选择独立窗口打开登录链接",
        font=("Segoe UI", 12, "bold"),
        fg=t["text_primary"],
        bg=t["canvas"],
        anchor="w",
    )
    title_lbl.pack(fill="x")

    subtitle_lbl = tk.Label(
        title_box,
        text="Handoff 链接选号 · 独立会话互不串号",
        font=("Segoe UI", 8),
        fg=t["text_muted"],
        bg=t["canvas"],
        anchor="w",
    )
    subtitle_lbl.pack(fill="x", pady=(1, 0))

    close_btn = tk.Label(
        top_row,
        text="✕",
        font=("Segoe UI", 10),
        fg=t["text_muted"],
        bg=t["canvas"],
        width=3,
        pady=2,
        cursor="hand2",
    )
    close_btn.pack(side="right", anchor="n")
    close_btn.bind("<Button-1>", on_close)
    close_btn.bind("<Enter>", lambda _e: close_btn.configure(fg=t["danger_fg"], bg=t["danger_bg"]))
    close_btn.bind("<Leave>", lambda _e: close_btn.configure(fg=t["text_muted"], bg=t["canvas"]))

    # URL preview capsule card
    url_outer = tk.Frame(header, bg=t["card_border"], padx=1, pady=1)
    url_outer.pack(fill="x", pady=(12, 0))

    url_inner = tk.Frame(url_outer, bg=t["surface"], padx=10, pady=7)
    url_inner.pack(fill="both", expand=True)

    host_pill = tk.Label(
        url_inner,
        text=f" {host} ",
        font=("Consolas", 8, "bold"),
        fg=t["accent"],
        bg=t["accent_soft"],
        padx=5,
        pady=2,
    )
    host_pill.pack(side="left")

    detail_lbl = tk.Label(
        url_inner,
        text=detail,
        font=("Consolas", 8),
        fg=t["text_muted"],
        bg=t["surface"],
        anchor="w",
    )
    detail_lbl.pack(side="left", fill="x", expand=True, padx=(8, 0))

    _bind_drag_widgets(
        [header, top_row, brand_badge, title_box, title_lbl, subtitle_lbl, url_outer, url_inner, host_pill, detail_lbl],
        on_start_drag,
        on_drag,
    )
    return header


def _style_account_card(card: dict[str, Any], mode: str) -> None:
    """Apply normal, hover, or keyboard-selected styling to a Bento account card."""
    t = PICKER_THEME
    if mode == "selected":
        bg_c = t["card_selected"]
        bd_c = t["card_border_sel"]
        k_bg, k_fg = t["kbd_sel_bg"], t["kbd_sel_fg"]
        tag_bg = t["accent_soft_sel"]
    elif mode == "hover":
        bg_c = t["card_hover"]
        bd_c = t["card_border_hover"]
        k_bg, k_fg = t["kbd_hover_bg"], t["kbd_hover_fg"]
        tag_bg = t["accent_soft"]
    else:
        bg_c = t["card_bg"]
        bd_c = t["card_border"]
        k_bg, k_fg = t["kbd_bg"], t["kbd_fg"]
        tag_bg = t["accent_soft"]

    card["outer"].configure(bg=bd_c)
    for part in card["bg_parts"]:
        part.configure(bg=bg_c)
    card["avatar"].configure(bg=bg_c)
    card["kbd"].configure(bg=k_bg, fg=k_fg)
    for tag_pill in card["tag_pills"]:
        tag_pill.configure(bg=tag_bg)


def _build_account_card(
    parent: Any,
    acc: dict[str, Any],
    index: int,
    avatar_color: str,
    on_choose: Any,
    on_hover: Any,
    on_leave: Any,
) -> dict[str, Any]:
    """Construct a single white Bento account card row."""
    import tkinter as tk

    t = PICKER_THEME
    idx_num = index + 1
    label = str(acc.get("label") or "").strip() or str(acc.get("email") or "Account")
    email = str(acc.get("email") or "").strip()
    tags = acc.get("tags") or []
    pinned = bool(acc.get("pinned"))
    initial = label[0].upper() if label else "A"

    outer = tk.Frame(parent, bg=t["card_border"], padx=1, pady=1, cursor="hand2")
    outer.pack(fill="x", pady=(0, 8))

    inner = tk.Frame(outer, bg=t["card_bg"], padx=12, pady=10, cursor="hand2")
    inner.pack(fill="both", expand=True)

    avatar = _draw_rounded_badge(
        inner, 38, t["card_bg"], avatar_color, initial, "#ffffff", font_size=12, radius=11
    )
    avatar.pack(side="left", padx=(0, 12))

    info = tk.Frame(inner, bg=t["card_bg"], cursor="hand2")
    info.pack(side="left", fill="x", expand=True)

    top_line = tk.Frame(info, bg=t["card_bg"], cursor="hand2")
    top_line.pack(fill="x")

    name_lbl = tk.Label(
        top_line,
        text=label,
        font=("Segoe UI", 10, "bold"),
        fg=t["text_primary"],
        bg=t["card_bg"],
        anchor="w",
        cursor="hand2",
    )
    name_lbl.pack(side="left")

    bg_parts: list[Any] = [inner, info, top_line, name_lbl]
    tag_pills: list[Any] = []
    extra_bindables: list[Any] = []

    if pinned:
        pin_pill = tk.Label(
            top_line,
            text="置顶",
            font=("Segoe UI", 8, "bold"),
            fg=t["pin_fg"],
            bg=t["pin_bg"],
            padx=5,
            pady=1,
            cursor="hand2",
        )
        pin_pill.pack(side="left", padx=(6, 0))
        extra_bindables.append(pin_pill)

    for raw_tag in tags[:2]:
        tag_text = str(raw_tag).strip()
        if not tag_text:
            continue
        tag_pill = tk.Label(
            top_line,
            text=tag_text,
            font=("Segoe UI", 8),
            fg=t["accent"],
            bg=t["accent_soft"],
            padx=5,
            pady=1,
            cursor="hand2",
        )
        tag_pill.pack(side="left", padx=(5, 0))
        tag_pills.append(tag_pill)
        extra_bindables.append(tag_pill)

    if email and email != label:
        email_lbl = tk.Label(
            info,
            text=email,
            font=("Segoe UI", 8),
            fg=t["text_muted"],
            bg=t["card_bg"],
            anchor="w",
            cursor="hand2",
        )
        email_lbl.pack(fill="x", pady=(2, 0))
        bg_parts.append(email_lbl)

    kbd = tk.Label(
        inner,
        text=f" {idx_num} ",
        font=("Consolas", 9, "bold"),
        fg=t["kbd_fg"],
        bg=t["kbd_bg"],
        padx=6,
        pady=3,
        cursor="hand2",
    )
    kbd.pack(side="right", padx=(10, 0))

    for widget in [outer, avatar, kbd, *bg_parts, *extra_bindables]:
        widget.bind("<Button-1>", lambda _e, aid=acc["id"]: on_choose(aid))
        widget.bind("<Enter>", lambda _e, r=index: on_hover(r))
        widget.bind("<Leave>", lambda _e, r=index: on_leave(r))

    return {
        "outer": outer,
        "bg_parts": bg_parts,
        "avatar": avatar,
        "kbd": kbd,
        "tag_pills": tag_pills,
        "acc_id": acc["id"],
    }


def _build_picker_actions(
    parent: Any,
    fallback_name: str,
    on_fallback: Any,
    on_cancel: Any,
) -> Any:
    """Build the clean bottom action row: fallback browser button + cancel button."""
    import tkinter as tk

    t = PICKER_THEME
    action_row = tk.Frame(parent, bg=t["canvas"], padx=18, pady=6)
    action_row.pack(fill="x")

    # Left: Open in default browser
    fb_outer = tk.Frame(action_row, bg=t["card_border"], padx=1, pady=1, cursor="hand2")
    fb_outer.pack(side="left", fill="x", expand=True)

    fb_inner = tk.Frame(fb_outer, bg=t["surface"], padx=12, pady=8, cursor="hand2")
    fb_inner.pack(fill="both", expand=True)

    fb_lbl = tk.Label(
        fb_inner,
        text=f"用默认浏览器 ({fallback_name}) 打开",
        font=("Segoe UI", 9, "bold"),
        fg=t["text_secondary"],
        bg=t["surface"],
        anchor="w",
        cursor="hand2",
    )
    fb_lbl.pack(side="left", fill="x", expand=True)

    fb_kbd = tk.Label(
        fb_inner,
        text=" 0 ",
        font=("Consolas", 8, "bold"),
        fg=t["kbd_fg"],
        bg=t["kbd_bg"],
        padx=5,
        pady=2,
        cursor="hand2",
    )
    fb_kbd.pack(side="right")

    def _fb_enter(_e: Any) -> None:
        fb_outer.configure(bg=t["card_border_hover"])
        fb_inner.configure(bg=t["card_hover"])
        fb_lbl.configure(bg=t["card_hover"], fg=t["accent"])
        fb_kbd.configure(bg=t["kbd_hover_bg"], fg=t["kbd_hover_fg"])

    def _fb_leave(_e: Any) -> None:
        fb_outer.configure(bg=t["card_border"])
        fb_inner.configure(bg=t["surface"])
        fb_lbl.configure(bg=t["surface"], fg=t["text_secondary"])
        fb_kbd.configure(bg=t["kbd_bg"], fg=t["kbd_fg"])

    for w_fb in (fb_outer, fb_inner, fb_lbl, fb_kbd):
        w_fb.bind("<Button-1>", on_fallback)
        w_fb.bind("<Enter>", _fb_enter)
        w_fb.bind("<Leave>", _fb_leave)

    # Right: Cancel button
    cancel_outer = tk.Frame(action_row, bg=t["card_border"], padx=1, pady=1, cursor="hand2")
    cancel_outer.pack(side="right", padx=(8, 0))

    cancel_inner = tk.Frame(cancel_outer, bg=t["surface"], padx=14, pady=8, cursor="hand2")
    cancel_inner.pack(fill="both", expand=True)

    cancel_lbl = tk.Label(
        cancel_inner,
        text="取消",
        font=("Segoe UI", 9),
        fg=t["text_secondary"],
        bg=t["surface"],
        cursor="hand2",
    )
    cancel_lbl.pack()

    def _cancel_enter(_e: Any) -> None:
        cancel_outer.configure(bg=t["danger_border"])
        cancel_inner.configure(bg=t["danger_bg"])
        cancel_lbl.configure(bg=t["danger_bg"], fg=t["danger_fg"])

    def _cancel_leave(_e: Any) -> None:
        cancel_outer.configure(bg=t["card_border"])
        cancel_inner.configure(bg=t["surface"])
        cancel_lbl.configure(bg=t["surface"], fg=t["text_secondary"])

    for w_cancel in (cancel_outer, cancel_inner, cancel_lbl):
        w_cancel.bind("<Button-1>", on_cancel)
        w_cancel.bind("<Enter>", _cancel_enter)
        w_cancel.bind("<Leave>", _cancel_leave)

    return action_row


def _build_picker_footer(parent: Any) -> Any:
    """Build the subtle keyboard shortcut legend at the bottom of the picker."""
    import tkinter as tk

    t = PICKER_THEME
    footer = tk.Frame(parent, bg=t["canvas"], padx=18, pady=8)
    footer.pack(fill="x")
    tk.Label(
        footer,
        text="↑↓ 选择   ·   Enter 确认   ·   1-9 快捷打开   ·   0 默认浏览器   ·   Esc 取消",
        font=("Segoe UI", 8),
        fg=t["text_muted"],
        bg=t["canvas"],
    ).pack()
    return footer


def _create_picker_window(
    url: str,
    store: VaultStore,
    launcher: BrowserLauncher,
) -> tuple[Any, dict[str, Any]]:
    """Create and lay out the Bento OAuth account picker Tk window without starting mainloop."""
    import tkinter as tk

    _enable_dpi_awareness()

    t = PICKER_THEME
    settings = store.get_settings()
    fallback = settings.get("router_fallback_browser", "edge")
    accounts = store.list_accounts()
    visible_accounts = accounts[:9]
    avatar_colors = _build_avatar_color_map(accounts)

    root = tk.Tk()
    root.title("Handoff — 链接选号")
    root.configure(bg=t["outer_border"])
    root.attributes("-topmost", True)
    root.overrideredirect(True)

    ico_path = _resolve_picker_icon_path()
    if ico_path is not None:
        try:
            root.iconbitmap(str(ico_path))
        except Exception:
            pass

    width = 528
    drag_state = {"x": 0, "y": 0}

    def _start_drag(event: Any) -> None:
        drag_state["x"] = event.x_root - root.winfo_x()
        drag_state["y"] = event.y_root - root.winfo_y()

    def _on_drag(event: Any) -> None:
        nx = event.x_root - drag_state["x"]
        ny = event.y_root - drag_state["y"]
        root.geometry(f"+{nx}+{ny}")

    def _close_only(_event: Any = None) -> None:
        try:
            root.destroy()
        except Exception:
            pass

    def _choose_account(acc_id: str) -> None:
        try:
            root.destroy()
        except Exception:
            pass
        launcher.launch(acc_id, mode="normal", target_url=url)

    def _choose_fallback(_event: Any = None) -> None:
        try:
            root.destroy()
        except Exception:
            pass
        open_in_fallback_browser(url, fallback=fallback)

    # Outer 1px border wrapper
    shell = tk.Frame(root, bg=t["canvas"])
    shell.pack(fill="both", expand=True, padx=1, pady=1)

    _build_picker_header(shell, url, _start_drag, _on_drag, _close_only)

    # Account cards list
    body = tk.Frame(shell, bg=t["canvas"], padx=18, pady=4)
    body.pack(fill="both", expand=True)

    row_widgets: list[dict[str, Any]] = []
    selected_idx = {"value": 0 if visible_accounts else -1}

    def _set_selected(new_idx: int) -> None:
        if not visible_accounts:
            return
        old_idx = selected_idx["value"]
        new_idx = max(0, min(len(visible_accounts) - 1, new_idx))
        selected_idx["value"] = new_idx
        if 0 <= old_idx < len(row_widgets) and old_idx != new_idx:
            _style_account_card(row_widgets[old_idx], "normal")
        _style_account_card(row_widgets[new_idx], "selected")

    def _on_row_hover(row_i: int) -> None:
        if 0 <= row_i < len(row_widgets):
            _style_account_card(
                row_widgets[row_i],
                "selected" if selected_idx["value"] == row_i else "hover",
            )

    def _on_row_leave(row_i: int) -> None:
        if 0 <= row_i < len(row_widgets):
            _style_account_card(
                row_widgets[row_i],
                "selected" if selected_idx["value"] == row_i else "normal",
            )

    if not visible_accounts:
        empty_outer = tk.Frame(body, bg=t["card_border"], padx=1, pady=1)
        empty_outer.pack(fill="x", pady=(0, 8))
        tk.Label(
            empty_outer,
            text="暂无已保存的独立窗口账号，请先在 Handoff 中添加账号。",
            font=("Segoe UI", 9),
            fg=t["text_secondary"],
            bg=t["surface"],
            pady=24,
        ).pack(fill="x")
    else:
        for i, acc in enumerate(visible_accounts):
            color = _resolve_avatar_color(acc, avatar_colors)
            card = _build_account_card(
                body,
                acc,
                i,
                color,
                _choose_account,
                _on_row_hover,
                _on_row_leave,
            )
            row_widgets.append(card)
            root.bind(str(i + 1), lambda _e, aid=acc["id"]: _choose_account(aid))
        _set_selected(0)

    fb_name = "Chrome" if fallback == "chrome" else "Edge"
    _build_picker_actions(shell, fb_name, _choose_fallback, _close_only)
    _build_picker_footer(shell)

    # Keyboard navigation
    def _on_up(_e: Any) -> None:
        if visible_accounts:
            _set_selected((selected_idx["value"] - 1) % len(visible_accounts))

    def _on_down(_e: Any) -> None:
        if visible_accounts:
            _set_selected((selected_idx["value"] + 1) % len(visible_accounts))

    def _on_enter(_e: Any) -> None:
        idx = selected_idx["value"]
        if 0 <= idx < len(visible_accounts):
            _choose_account(visible_accounts[idx]["id"])
        else:
            _choose_fallback()

    root.bind("<Up>", _on_up)
    root.bind("<Down>", _on_down)
    root.bind("<Return>", _on_enter)
    root.bind("0", _choose_fallback)
    root.bind("<Escape>", _close_only)

    # Auto-measure exact height and center on screen
    root.update_idletasks()
    height = min(740, max(240, root.winfo_reqheight()))
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    x = max(20, (sw - width) // 2)
    y = max(20, (sh - height) // 2)
    root.geometry(f"{width}x{height}+{x}+{y}")
    _apply_windows_rounded_corners(root)

    return root, {"rows": row_widgets, "selected": selected_idx, "avatar_colors": avatar_colors}


def show_picker_popup(url: str, store: VaultStore, launcher: BrowserLauncher) -> None:
    """Display a Material 3 Bento topmost Tkinter account picker for OAuth URLs."""
    root, _ = _create_picker_window(url, store, launcher)
    root.focus_force()
    root.mainloop()


def route_url(url: str, force_picker: bool = False) -> dict[str, Any]:
    """Route a URL either to the OAuth account picker or straight to the everyday fallback browser."""
    safe_url = validate_browser_url(url)
    store = VaultStore()
    launcher = BrowserLauncher(store)
    settings = store.get_settings()
    patterns = settings.get("router_patterns", DEFAULT_SETTINGS["router_patterns"])
    fallback = settings.get("router_fallback_browser", "edge")

    if force_picker or url_matches_patterns(safe_url, patterns):
        show_picker_popup(safe_url, store, launcher)
        return {"ok": True, "routed": "picker", "url": safe_url}

    return open_in_fallback_browser(safe_url, fallback=fallback)


if __name__ == "__main__":
    argv = sys.argv[1:]
    force_test = "--test" in argv
    urls = [a for a in argv if not a.startswith("--")]
    target_url = urls[0] if urls else (SAMPLE_OAUTH_TEST_URL if force_test else "")
    if target_url:
        route_url(target_url, force_picker=force_test)
