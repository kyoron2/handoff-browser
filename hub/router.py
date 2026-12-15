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


def _resolve_frozen_gui_exe(executable: str | None = None) -> Path:
    """Resolve the GUI Handoff.exe path when running frozen (even if invoked via handoff-cli.exe)."""
    exe_path = Path(executable if executable is not None else sys.executable).resolve()
    gui_sibling = exe_path.parent / ("Handoff.exe" if os.name == "nt" else "Handoff")
    if gui_sibling.exists():
        return gui_sibling
    return exe_path


def _router_command(frozen: bool | None = None, executable: str | None = None) -> str:
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if is_frozen:
        exe = str(_resolve_frozen_gui_exe(executable))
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
        cmd = [str(_resolve_frozen_gui_exe()), "--route-url", test_url, "--test"]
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

# Material 3 (Material You) Bento Light palette (kept in sync with web/styles.css)
PICKER_THEME: dict[str, str] = {
    "outer_border": "#dde3ec",
    "canvas": "#eef1f5",
    "surface": "#ffffff",
    "subtle": "#f3f5f8",
    "card_bg": "#ffffff",
    "card_hover": "#f8fbff",
    "card_selected": "#f2f7ff",
    "card_border": "#e3e8f0",
    "card_border_hover": "#93c5fd",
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
    "close_bg": "#e5eaf1",
    "danger_bg": "#fef2f2",
    "danger_border": "#fca5a5",
    "danger_fg": "#dc2626",
}


def _hex_to_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    raw = (color or "#ffffff").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        return (255, 255, 255, alpha)
    return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16), alpha)


def _get_pil_modules() -> tuple[Any, Any, Any, Any] | None:
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageTk

        return Image, ImageDraw, ImageFilter, ImageTk
    except Exception:
        return None


def _render_bento_surface(
    width: int,
    height: int,
    bg_hex: str,
    card_box: tuple[int, int, int, int],
    radius: int,
    fill_hex: str,
    border_rgba: tuple[int, int, int, int] | None = None,
    border_width: float = 1.0,
    shadow_rgba: tuple[int, int, int, int] | None = None,
    shadow_offset: tuple[int, int] = (0, 3),
    shadow_blur: int = 6,
    overlays: list[tuple[tuple[int, int, int, int], int, str]] | None = None,
) -> Any | None:
    """Render a 2x-supersampled anti-aliased Material 3 Bento card + pills via Pillow."""
    pil = _get_pil_modules()
    if pil is None:
        return None
    Image, ImageDraw, ImageFilter, ImageTk = pil

    ss = 2
    sw, sh = max(2, width * ss), max(2, height * ss)
    base = Image.new("RGBA", (sw, sh), _hex_to_rgba(bg_hex, 255))

    x0, y0, x1, y1 = (c * ss for c in card_box)
    r = max(2, radius * ss)

    if shadow_rgba is not None and shadow_blur > 0:
        shadow_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow_layer)
        ox, oy = shadow_offset[0] * ss, shadow_offset[1] * ss
        sdraw.rounded_rectangle((x0 + ox, y0 + oy, x1 + ox, y1 + oy), radius=r, fill=shadow_rgba)
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=shadow_blur * ss))
        base = Image.alpha_composite(base, shadow_layer)

    card_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card_layer)
    bw = max(1, int(round(border_width * ss))) if border_rgba is not None else 0
    draw.rounded_rectangle(
        (x0, y0, x1, y1),
        radius=r,
        fill=_hex_to_rgba(fill_hex, 255),
        outline=border_rgba,
        width=bw,
    )

    for obox, oradius, ofill in overlays or []:
        ox0, oy0, ox1, oy1 = (c * ss for c in obox)
        if ox1 <= ox0 or oy1 <= oy0:
            continue
        orad = min(max(1, oradius * ss), (ox1 - ox0) // 2, (oy1 - oy0) // 2)
        draw.rounded_rectangle((ox0, oy0, ox1, oy1), radius=orad, fill=_hex_to_rgba(ofill, 255))

    composed = Image.alpha_composite(base, card_layer).convert("RGB")
    resampling = getattr(Image, "Resampling", Image).LANCZOS
    final_img = composed.resize((width, height), resampling)
    return ImageTk.PhotoImage(final_img)


def _draw_fallback_rounded_rect(
    canvas: Any,
    box: tuple[int, int, int, int],
    radius: int,
    fill: str,
    outline: str = "",
    width: int = 1,
) -> list[int]:
    """Fallback rounded rectangle drawn directly on tk.Canvas when Pillow is unavailable."""
    x0, y0, x1, y1 = box
    r = min(radius, max(1, (x1 - x0) // 2), max(1, (y1 - y0) // 2))
    pts = [
        x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
        x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
        x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
    ]
    item = canvas.create_polygon(pts, smooth=True, fill=fill, outline=outline, width=width)
    return [item]


def _truncate_text_to_width(text: str, font_obj: Any, max_px: int) -> str:
    """Truncate text with ellipsis so its rendered pixel width fits within max_px."""
    if not text or max_px <= 16:
        return ""
    if font_obj.measure(text) <= max_px:
        return text
    ell = "..."
    ell_w = font_obj.measure(ell)
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font_obj.measure(text[:mid]) + ell_w <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() + ell) if lo > 0 else ell


def _get_ui_scale(root: Any) -> float:
    """Return physical-to-logical scale factor on Windows DPI-aware Tkinter."""
    try:
        tk_scaling = float(root.tk.call("tk", "scaling"))
        return max(1.0, min(2.25, tk_scaling / (96.0 / 72.0)))
    except Exception:
        return 1.0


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
    """Extract (host, detail) for the picker URL preview Bento card."""
    parsed = urlparse(url)
    host = parsed.netloc or "accounts.google.com"
    qs = parse_qs(parsed.query)
    redirect_uri = (qs.get("redirect_uri") or [""])[0]
    if redirect_uri:
        detail = f"回调: {redirect_uri}"
    else:
        path = parsed.path or "/"
        detail = f"{path}?{parsed.query}" if parsed.query else path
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
    radius: int = 12,
    shadow: bool = False,
) -> Any:
    """Draw a crisp 2x-supersampled anti-aliased rounded-square squircle badge."""
    import tkinter as tk

    pad = 4 if shadow else 1
    cw = size + pad * 2
    ch = size + pad * 2
    cv = tk.Canvas(parent, width=cw, height=ch, bg=bg_parent, highlightthickness=0, bd=0)
    box = (pad, pad - (1 if shadow else 0), pad + size, pad + size - (1 if shadow else 0))
    photo = _render_bento_surface(
        cw,
        ch,
        bg_parent,
        box,
        radius=radius,
        fill_hex=fill_color,
        shadow_rgba=(15, 23, 42, 34) if shadow else None,
        shadow_offset=(0, 2),
        shadow_blur=3 if shadow else 0,
    )
    if photo is not None:
        cv._photo = photo  # type: ignore[attr-defined]
        cv.create_image(0, 0, anchor="nw", image=photo)
    else:
        _draw_fallback_rounded_rect(cv, box, radius, fill=fill_color)
    cx = (box[0] + box[2]) / 2
    cy = (box[1] + box[3]) / 2
    cv.create_text(cx, cy, text=text, fill=text_color, font=("Segoe UI", font_size, "bold"))
    return cv


def _build_close_button(parent: Any, scale: float, on_close: Any) -> Any:
    """Build a circular anti-aliased close button."""
    import tkinter as tk

    t = PICKER_THEME
    sz = int(round(32 * scale))
    cv = tk.Canvas(parent, width=sz, height=sz, bg=t["canvas"], highlightthickness=0, bd=0, cursor="hand2")
    box = (2, 2, sz - 2, sz - 2)
    rad = (sz - 4) // 2

    photos: dict[str, Any] = {}
    for mode, fill_c in (("normal", t["canvas"]), ("hover", t["danger_bg"])):
        p = _render_bento_surface(sz, sz, t["canvas"], box, radius=rad, fill_hex=fill_c, shadow_blur=0)
        if p is not None:
            photos[mode] = p
    cv._photos = photos  # type: ignore[attr-defined]

    bg_item: int | None = None
    if "normal" in photos:
        bg_item = cv.create_image(0, 0, anchor="nw", image=photos["normal"])
    else:
        bg_item = _draw_fallback_rounded_rect(cv, box, rad, fill=t["canvas"])[0]

    txt_item = cv.create_text(sz / 2, sz / 2, text="✕", fill=t["text_muted"], font=("Segoe UI", 10))

    def _enter(_e: Any) -> None:
        if "hover" in photos and bg_item is not None:
            cv.itemconfigure(bg_item, image=photos["hover"])
        elif bg_item is not None:
            cv.itemconfigure(bg_item, fill=t["danger_bg"])
        cv.itemconfigure(txt_item, fill=t["danger_fg"])

    def _leave(_e: Any) -> None:
        if "normal" in photos and bg_item is not None:
            cv.itemconfigure(bg_item, image=photos["normal"])
        elif bg_item is not None:
            cv.itemconfigure(bg_item, fill=t["canvas"])
        cv.itemconfigure(txt_item, fill=t["text_muted"])

    cv.bind("<Button-1>", on_close)
    cv.bind("<Enter>", _enter)
    cv.bind("<Leave>", _leave)
    return cv


def _build_picker_header(
    parent: Any,
    url: str,
    canvas_w: int,
    scale: float,
    on_start_drag: Any,
    on_drag: Any,
    on_close: Any,
) -> Any:
    """Build the draggable Bento header and rounded floating URL preview card."""
    import tkinter as tk
    from tkinter import font as tkfont

    t = PICKER_THEME
    s = lambda px: int(round(px * scale))
    host, detail = _parse_url_preview(url)

    header = tk.Frame(parent, bg=t["canvas"], padx=s(16), pady=s(12))
    header.pack(fill="x")

    top_row = tk.Frame(header, bg=t["canvas"], padx=s(6))
    top_row.pack(fill="x")

    brand_badge = _draw_rounded_badge(
        top_row, s(38), t["canvas"], t["brand_bg"], "H", "#ffffff", font_size=13, radius=s(12), shadow=True
    )
    brand_badge.pack(side="left", padx=(0, s(10)))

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
    subtitle_lbl.pack(fill="x", pady=(s(1), 0))

    close_btn = _build_close_button(top_row, scale, on_close)
    close_btn.pack(side="right", anchor="n")

    # Floating rounded Bento URL preview card
    pad_x = s(6)
    pad_top = s(3)
    card_h = s(46)
    url_h = card_h + pad_top + s(8)
    card_box = (pad_x, pad_top, canvas_w - pad_x, pad_top + card_h)
    card_rad = s(16)

    host_font = tkfont.Font(family="Consolas", size=8, weight="bold")
    detail_font = tkfont.Font(family="Consolas", size=8)

    host_pill_h = s(24)
    host_pad_x = s(10)
    host_max_w = int((card_box[2] - card_box[0]) * 0.48)
    host_text = _truncate_text_to_width(host, host_font, host_max_w - host_pad_x * 2)
    host_pill_w = host_font.measure(host_text) + host_pad_x * 2

    pill_x0 = card_box[0] + s(12)
    pill_y0 = card_box[1] + (card_h - host_pill_h) // 2
    pill_box = (pill_x0, pill_y0, pill_x0 + host_pill_w, pill_y0 + host_pill_h)

    detail_x = pill_box[2] + s(10)
    detail_max_w = card_box[2] - s(14) - detail_x
    detail_text = _truncate_text_to_width(detail, detail_font, detail_max_w)

    url_cv = tk.Canvas(header, width=canvas_w, height=url_h, bg=t["canvas"], highlightthickness=0, bd=0)
    url_cv.pack(pady=(s(8), 0))

    photo = _render_bento_surface(
        canvas_w,
        url_h,
        t["canvas"],
        card_box,
        radius=card_rad,
        fill_hex=t["surface"],
        border_rgba=(15, 23, 42, 14),
        border_width=1.0,
        shadow_rgba=(15, 23, 42, 18),
        shadow_offset=(0, s(3)),
        shadow_blur=s(5),
        overlays=[(pill_box, host_pill_h // 2, t["accent_soft"])],
    )
    if photo is not None:
        url_cv._photo = photo  # type: ignore[attr-defined]
        url_cv.create_image(0, 0, anchor="nw", image=photo)
    else:
        _draw_fallback_rounded_rect(url_cv, card_box, card_rad, fill=t["surface"], outline=t["card_border"])
        _draw_fallback_rounded_rect(url_cv, pill_box, host_pill_h // 2, fill=t["accent_soft"])

    cy = card_box[1] + card_h / 2
    url_cv.create_text(
        (pill_box[0] + pill_box[2]) / 2,
        cy,
        text=host_text,
        fill=t["accent"],
        font=host_font,
    )
    if detail_text:
        url_cv.create_text(
            detail_x,
            cy,
            text=detail_text,
            fill=t["text_muted"],
            font=detail_font,
            anchor="w",
        )

    _bind_drag_widgets(
        [header, top_row, brand_badge, title_box, title_lbl, subtitle_lbl, url_cv],
        on_start_drag,
        on_drag,
    )
    return header


def _render_account_card_photo(card: dict[str, Any], mode: str) -> Any | None:
    """Lazily render and cache the 2x-supersampled Pillow surface for an account card state."""
    photos: dict[str, Any] = card["photos"]
    if mode in photos:
        return photos[mode]

    t = PICKER_THEME
    s = card["scale"]
    if mode == "selected":
        fill_hex = t["card_selected"]
        border_rgba = _hex_to_rgba(t["card_border_sel"], 255)
        border_w = 1.8
        shadow_rgba = (22, 119, 255, 34)
        shadow_off = (0, int(round(4 * s)))
        shadow_blur = int(round(6 * s))
        kbd_bg = t["kbd_sel_bg"]
        tag_bg = t["accent_soft_sel"]
    elif mode == "hover":
        fill_hex = t["card_hover"]
        border_rgba = _hex_to_rgba(t["card_border_hover"], 255)
        border_w = 1.4
        shadow_rgba = (22, 119, 255, 24)
        shadow_off = (0, int(round(4 * s)))
        shadow_blur = int(round(6 * s))
        kbd_bg = t["kbd_hover_bg"]
        tag_bg = t["accent_soft"]
    else:
        fill_hex = t["card_bg"]
        border_rgba = (15, 23, 42, 14)
        border_w = 1.0
        shadow_rgba = (15, 23, 42, 18)
        shadow_off = (0, int(round(3 * s)))
        shadow_blur = int(round(5 * s))
        kbd_bg = t["kbd_bg"]
        tag_bg = t["accent_soft"]

    overlays: list[tuple[tuple[int, int, int, int], int, str]] = [
        (card["avatar_box"], card["avatar_rad"], card["avatar_color"]),
        (card["kbd_box"], card["kbd_rad"], kbd_bg),
    ]
    if card["pin_box"] is not None:
        overlays.append((card["pin_box"], card["pill_rad"], t["pin_bg"]))
    for tbox in card["tag_boxes"]:
        overlays.append((tbox, card["pill_rad"], tag_bg))

    photo = _render_bento_surface(
        card["cw"],
        card["ch"],
        t["canvas"],
        card["card_box"],
        radius=card["card_rad"],
        fill_hex=fill_hex,
        border_rgba=border_rgba,
        border_width=border_w,
        shadow_rgba=shadow_rgba,
        shadow_offset=shadow_off,
        shadow_blur=shadow_blur,
        overlays=overlays,
    )
    if photo is not None:
        photos[mode] = photo
    return photo


def _style_account_card(card: dict[str, Any], mode: str) -> None:
    """Switch a Bento account card smoothly between normal, hover, and selected states."""
    t = PICKER_THEME
    cv = card["canvas"]
    kbd_fg = (
        t["kbd_sel_fg"]
        if mode == "selected"
        else (t["kbd_hover_fg"] if mode == "hover" else t["kbd_fg"])
    )
    photo = _render_account_card_photo(card, mode)
    if photo is not None and card["bg_item"] is not None:
        cv.itemconfigure(card["bg_item"], image=photo)
    elif card["fallback_bg"] is not None:
        fill_c = t["card_selected"] if mode == "selected" else (t["card_hover"] if mode == "hover" else t["card_bg"])
        bd_c = (
            t["card_border_sel"]
            if mode == "selected"
            else (t["card_border_hover"] if mode == "hover" else t["card_border"])
        )
        kbd_bg = t["kbd_sel_bg"] if mode == "selected" else (t["kbd_hover_bg"] if mode == "hover" else t["kbd_bg"])
        cv.itemconfigure(card["fallback_bg"], fill=fill_c, outline=bd_c, width=2 if mode == "selected" else 1)
        if card["fallback_kbd"] is not None:
            cv.itemconfigure(card["fallback_kbd"], fill=kbd_bg)
    cv.itemconfigure(card["kbd_text"], fill=kbd_fg)


def _build_account_card(
    parent: Any,
    acc: dict[str, Any],
    index: int,
    avatar_color: str,
    canvas_w: int,
    scale: float,
    on_choose: Any,
    on_hover: Any,
    on_leave: Any,
) -> dict[str, Any]:
    """Construct a Material 3 floating Bento account card with squircle avatar and pill chips."""
    import tkinter as tk
    from tkinter import font as tkfont

    t = PICKER_THEME
    s = lambda px: int(round(px * scale))

    idx_num = index + 1
    label = str(acc.get("label") or "").strip() or str(acc.get("email") or "Account")
    email = str(acc.get("email") or "").strip()
    show_email = bool(email and email != label)
    tags = [str(raw).strip() for raw in (acc.get("tags") or [])[:2] if str(raw).strip()]
    pinned = bool(acc.get("pinned"))
    initial = label[0].upper() if label else "A"

    pad_x = s(6)
    pad_top = s(3)
    card_h = s(70)
    ch = card_h + pad_top + s(8)
    card_box = (pad_x, pad_top, canvas_w - pad_x, pad_top + card_h)
    card_rad = s(18)

    avatar_sz = s(42)
    avatar_x0 = card_box[0] + s(14)
    avatar_y0 = card_box[1] + (card_h - avatar_sz) // 2
    avatar_box = (avatar_x0, avatar_y0, avatar_x0 + avatar_sz, avatar_y0 + avatar_sz)
    avatar_rad = s(13)

    kbd_w, kbd_h = s(30), s(28)
    kbd_x1 = card_box[2] - s(14)
    kbd_x0 = kbd_x1 - kbd_w
    kbd_y0 = card_box[1] + (card_h - kbd_h) // 2
    kbd_box = (kbd_x0, kbd_y0, kbd_x1, kbd_y0 + kbd_h)
    kbd_rad = kbd_h // 2

    name_font = tkfont.Font(family="Segoe UI", size=10, weight="bold")
    email_font = tkfont.Font(family="Segoe UI", size=8)
    pill_font = tkfont.Font(family="Segoe UI", size=8)
    pin_font = tkfont.Font(family="Segoe UI", size=8, weight="bold")
    avatar_font = tkfont.Font(family="Segoe UI", size=12, weight="bold")
    kbd_font = tkfont.Font(family="Consolas", size=9, weight="bold")

    text_x = avatar_box[2] + s(13)
    right_limit = kbd_box[0] - s(12)
    avail_w = max(s(80), right_limit - text_x)

    pill_h = s(20)
    pill_rad = pill_h // 2
    pill_pad_x = s(8)
    pill_gap = s(6)

    top_cy = card_box[1] + (s(24) if show_email else card_h // 2)
    bot_cy = card_box[1] + s(48)
    pill_y0 = top_cy - pill_h // 2

    # Reserve space for label first, then place pinned & tag pills inline
    max_label_w = int(avail_w * (0.62 if (pinned or tags) else 1.0))
    label_text = _truncate_text_to_width(label, name_font, max_label_w)
    cursor_x = text_x + name_font.measure(label_text) + s(8)

    pin_box: tuple[int, int, int, int] | None = None
    if pinned:
        pw = pin_font.measure("置顶") + pill_pad_x * 2
        if cursor_x + pw <= right_limit:
            pin_box = (cursor_x, pill_y0, cursor_x + pw, pill_y0 + pill_h)
            cursor_x = pin_box[2] + pill_gap

    tag_boxes: list[tuple[int, int, int, int]] = []
    tag_texts: list[str] = []
    for tag_text in tags:
        tw = pill_font.measure(tag_text) + pill_pad_x * 2
        if cursor_x + tw <= right_limit:
            tbox = (cursor_x, pill_y0, cursor_x + tw, pill_y0 + pill_h)
            tag_boxes.append(tbox)
            tag_texts.append(tag_text)
            cursor_x = tbox[2] + pill_gap

    email_text = _truncate_text_to_width(email, email_font, avail_w) if show_email else ""

    cv = tk.Canvas(parent, width=canvas_w, height=ch, bg=t["canvas"], highlightthickness=0, bd=0, cursor="hand2")
    cv.pack()

    card: dict[str, Any] = {
        "canvas": cv,
        "cw": canvas_w,
        "ch": ch,
        "scale": scale,
        "card_box": card_box,
        "card_rad": card_rad,
        "avatar_box": avatar_box,
        "avatar_rad": avatar_rad,
        "avatar_color": avatar_color,
        "kbd_box": kbd_box,
        "kbd_rad": kbd_rad,
        "pin_box": pin_box,
        "tag_boxes": tag_boxes,
        "pill_rad": pill_rad,
        "photos": {},
        "bg_item": None,
        "fallback_bg": None,
        "fallback_kbd": None,
        "kbd_text": None,
        "acc_id": acc["id"],
    }

    init_photo = _render_account_card_photo(card, "normal")
    if init_photo is not None:
        card["bg_item"] = cv.create_image(0, 0, anchor="nw", image=init_photo)
    else:
        card["fallback_bg"] = _draw_fallback_rounded_rect(
            cv, card_box, card_rad, fill=t["card_bg"], outline=t["card_border"]
        )[0]
        _draw_fallback_rounded_rect(cv, avatar_box, avatar_rad, fill=avatar_color)
        card["fallback_kbd"] = _draw_fallback_rounded_rect(cv, kbd_box, kbd_rad, fill=t["kbd_bg"])[0]
        if pin_box is not None:
            _draw_fallback_rounded_rect(cv, pin_box, pill_rad, fill=t["pin_bg"])
        for tbox in tag_boxes:
            _draw_fallback_rounded_rect(cv, tbox, pill_rad, fill=t["accent_soft"])

    # Keep font references alive on canvas
    cv._fonts = (name_font, email_font, pill_font, pin_font, avatar_font, kbd_font)  # type: ignore[attr-defined]
    cv._card_ref = card  # type: ignore[attr-defined]

    cv.create_text(
        (avatar_box[0] + avatar_box[2]) / 2,
        (avatar_box[1] + avatar_box[3]) / 2,
        text=initial,
        fill="#ffffff",
        font=avatar_font,
    )
    cv.create_text(text_x, top_cy, text=label_text, fill=t["text_primary"], font=name_font, anchor="w")

    if pin_box is not None:
        cv.create_text(
            (pin_box[0] + pin_box[2]) / 2,
            top_cy,
            text="置顶",
            fill=t["pin_fg"],
            font=pin_font,
        )
    for tbox, ttxt in zip(tag_boxes, tag_texts):
        cv.create_text(
            (tbox[0] + tbox[2]) / 2,
            top_cy,
            text=ttxt,
            fill=t["accent"],
            font=pill_font,
        )
    if email_text:
        cv.create_text(text_x, bot_cy, text=email_text, fill=t["text_muted"], font=email_font, anchor="w")

    card["kbd_text"] = cv.create_text(
        (kbd_box[0] + kbd_box[2]) / 2,
        (kbd_box[1] + kbd_box[3]) / 2,
        text=str(idx_num),
        fill=t["kbd_fg"],
        font=kbd_font,
    )

    cv.bind("<Button-1>", lambda _e, aid=acc["id"]: on_choose(aid))
    cv.bind("<Enter>", lambda _e, r=index: on_hover(r))
    cv.bind("<Leave>", lambda _e, r=index: on_leave(r))
    return card


def _build_empty_card(parent: Any, canvas_w: int, scale: float) -> Any:
    """Build a floating rounded white Bento empty-state card."""
    import tkinter as tk

    t = PICKER_THEME
    s = lambda px: int(round(px * scale))
    pad_x, pad_top, card_h = s(6), s(3), s(74)
    ch = card_h + pad_top + s(8)
    box = (pad_x, pad_top, canvas_w - pad_x, pad_top + card_h)
    rad = s(18)

    cv = tk.Canvas(parent, width=canvas_w, height=ch, bg=t["canvas"], highlightthickness=0, bd=0)
    cv.pack()
    photo = _render_bento_surface(
        canvas_w,
        ch,
        t["canvas"],
        box,
        radius=rad,
        fill_hex=t["surface"],
        border_rgba=(15, 23, 42, 14),
        border_width=1.0,
        shadow_rgba=(15, 23, 42, 18),
        shadow_offset=(0, s(3)),
        shadow_blur=s(5),
    )
    if photo is not None:
        cv._photo = photo  # type: ignore[attr-defined]
        cv.create_image(0, 0, anchor="nw", image=photo)
    else:
        _draw_fallback_rounded_rect(cv, box, rad, fill=t["surface"], outline=t["card_border"])
    cv.create_text(
        canvas_w / 2,
        box[1] + card_h / 2,
        text="暂无已保存的独立窗口账号，请先在 Handoff 中添加账号。",
        fill=t["text_secondary"],
        font=("Segoe UI", 9),
    )
    return cv


def _build_pill_button(
    parent: Any,
    width: int,
    height: int,
    scale: float,
    label: str,
    on_click: Any,
    kbd_text: str = "",
    danger: bool = False,
) -> Any:
    """Build a floating rounded pill Bento button with smooth hover state."""
    import tkinter as tk

    t = PICKER_THEME
    s = lambda px: int(round(px * scale))
    pad_x = s(5)
    pad_top = s(3)
    btn_h = height - pad_top - s(7)
    box = (pad_x, pad_top, width - pad_x, pad_top + btn_h)
    rad = btn_h // 2

    kbd_w, kbd_h = s(28), s(24)
    kbd_box = (
        box[2] - s(10) - kbd_w,
        box[1] + (btn_h - kbd_h) // 2,
        box[2] - s(10),
        box[1] + (btn_h + kbd_h) // 2,
    )

    cv = tk.Canvas(parent, width=width, height=height, bg=t["canvas"], highlightthickness=0, bd=0, cursor="hand2")

    hover_fill = t["danger_bg"] if danger else t["card_hover"]
    hover_border = _hex_to_rgba(t["danger_border"] if danger else t["card_border_hover"], 255)
    hover_fg = t["danger_fg"] if danger else t["accent"]

    photos: dict[str, Any] = {}
    for mode in ("normal", "hover"):
        overlays = []
        if kbd_text:
            overlays.append((kbd_box, kbd_h // 2, t["kbd_hover_bg"] if mode == "hover" else t["kbd_bg"]))
        p = _render_bento_surface(
            width,
            height,
            t["canvas"],
            box,
            radius=rad,
            fill_hex=hover_fill if mode == "hover" else t["surface"],
            border_rgba=hover_border if mode == "hover" else (15, 23, 42, 14),
            border_width=1.4 if mode == "hover" else 1.0,
            shadow_rgba=(15, 23, 42, 18),
            shadow_offset=(0, s(3)),
            shadow_blur=s(5),
            overlays=overlays,
        )
        if p is not None:
            photos[mode] = p
    cv._photos = photos  # type: ignore[attr-defined]

    bg_item: int | None = None
    fallback_bg: int | None = None
    if "normal" in photos:
        bg_item = cv.create_image(0, 0, anchor="nw", image=photos["normal"])
    else:
        fallback_bg = _draw_fallback_rounded_rect(cv, box, rad, fill=t["surface"], outline=t["card_border"])[0]
        if kbd_text:
            _draw_fallback_rounded_rect(cv, kbd_box, kbd_h // 2, fill=t["kbd_bg"])

    cy = box[1] + btn_h / 2
    if kbd_text:
        lbl_item = cv.create_text(
            box[0] + s(16),
            cy,
            text=label,
            fill=t["text_secondary"],
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        kbd_item = cv.create_text(
            (kbd_box[0] + kbd_box[2]) / 2,
            cy,
            text=kbd_text,
            fill=t["kbd_fg"],
            font=("Consolas", 8, "bold"),
        )
    else:
        lbl_item = cv.create_text(
            (box[0] + box[2]) / 2,
            cy,
            text=label,
            fill=t["text_secondary"],
            font=("Segoe UI", 9),
        )
        kbd_item = None

    def _enter(_e: Any) -> None:
        if "hover" in photos and bg_item is not None:
            cv.itemconfigure(bg_item, image=photos["hover"])
        elif fallback_bg is not None:
            cv.itemconfigure(fallback_bg, fill=hover_fill, outline=t["danger_border"] if danger else t["card_border_hover"])
        cv.itemconfigure(lbl_item, fill=hover_fg)
        if kbd_item is not None:
            cv.itemconfigure(kbd_item, fill=t["kbd_hover_fg"])

    def _leave(_e: Any) -> None:
        if "normal" in photos and bg_item is not None:
            cv.itemconfigure(bg_item, image=photos["normal"])
        elif fallback_bg is not None:
            cv.itemconfigure(fallback_bg, fill=t["surface"], outline=t["card_border"])
        cv.itemconfigure(lbl_item, fill=t["text_secondary"])
        if kbd_item is not None:
            cv.itemconfigure(kbd_item, fill=t["kbd_fg"])

    cv.bind("<Button-1>", on_click)
    cv.bind("<Enter>", _enter)
    cv.bind("<Leave>", _leave)
    return cv


def _build_picker_actions(
    parent: Any,
    canvas_w: int,
    scale: float,
    fallback_name: str,
    on_fallback: Any,
    on_cancel: Any,
) -> Any:
    """Build the clean rounded pill action bar: default browser + cancel."""
    import tkinter as tk

    t = PICKER_THEME
    s = lambda px: int(round(px * scale))
    action_row = tk.Frame(parent, bg=t["canvas"], padx=s(16), pady=s(2))
    action_row.pack(fill="x")

    btn_h = s(52)
    cancel_w = s(106)
    fb_w = max(s(220), canvas_w - cancel_w)

    fb_btn = _build_pill_button(
        action_row,
        width=fb_w,
        height=btn_h,
        scale=scale,
        label=f"用默认浏览器 ({fallback_name}) 打开",
        on_click=on_fallback,
        kbd_text="0",
        danger=False,
    )
    fb_btn.pack(side="left")

    cancel_btn = _build_pill_button(
        action_row,
        width=cancel_w,
        height=btn_h,
        scale=scale,
        label="取消",
        on_click=on_cancel,
        danger=True,
    )
    cancel_btn.pack(side="right")
    return action_row


def _build_picker_footer(parent: Any, scale: float) -> Any:
    """Build the subtle keyboard shortcut legend at the bottom of the picker."""
    import tkinter as tk

    t = PICKER_THEME
    s = lambda px: int(round(px * scale))
    footer = tk.Frame(parent, bg=t["canvas"], padx=s(16), pady=s(8))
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
    """Create and lay out the Material 3 Bento OAuth account picker without starting mainloop."""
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

    scale = _get_ui_scale(root)
    s = lambda px: int(round(px * scale))
    width = s(544)
    canvas_w = width - s(32) - 2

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

    shell = tk.Frame(root, bg=t["canvas"])
    shell.pack(fill="both", expand=True, padx=1, pady=1)

    _build_picker_header(shell, url, canvas_w, scale, _start_drag, _on_drag, _close_only)

    body = tk.Frame(shell, bg=t["canvas"], padx=s(16), pady=s(2))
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
        _build_empty_card(body, canvas_w, scale)
    else:
        for i, acc in enumerate(visible_accounts):
            color = _resolve_avatar_color(acc, avatar_colors)
            card = _build_account_card(
                body,
                acc,
                i,
                color,
                canvas_w,
                scale,
                _choose_account,
                _on_row_hover,
                _on_row_leave,
            )
            row_widgets.append(card)
            root.bind(str(i + 1), lambda _e, aid=acc["id"]: _choose_account(aid))
        _set_selected(0)

    fb_name = "Chrome" if fallback == "chrome" else "Edge"
    _build_picker_actions(shell, canvas_w, scale, fb_name, _choose_fallback, _close_only)
    _build_picker_footer(shell, scale)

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

    root.update_idletasks()
    height = min(s(820), max(s(240), root.winfo_reqheight()))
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
