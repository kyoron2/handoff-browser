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
        "message": "已弹出 OAuth 选号浮窗（按 1-9 选择账号，按 0 或 Esc 放行默认浏览器）",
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


def show_picker_popup(url: str, store: VaultStore, launcher: BrowserLauncher) -> None:
    """Display a sleek Spotlight-style topmost Tkinter account picker for OAuth URLs."""
    import tkinter as tk

    _enable_dpi_awareness()

    settings = store.get_settings()
    fallback = settings.get("router_fallback_browser", "edge")
    accounts = store.list_accounts()

    parsed = urlparse(url)
    host = parsed.netloc or "accounts.google.com"
    qs = parse_qs(parsed.query)
    redirect_uri = (qs.get("redirect_uri") or [""])[0]

    # Modern Slate / Fluent Dark palette
    outer_border = "#2d3748"
    bg = "#0f1420"
    header_bg = "#131a29"
    card_bg = "#182133"
    card_hover = "#22304a"
    card_selected = "#1e3a6e"
    card_border = "#243047"
    card_border_sel = "#3b82f6"
    divider = "#1e293b"
    text_primary = "#f8fafc"
    text_secondary = "#94a3b8"
    text_muted = "#64748b"
    accent = "#38bdf8"
    accent_bg = "#132a44"
    pin_color = "#fbbf24"
    kbd_bg = "#0f172a"
    kbd_fg = "#cbd5e1"
    kbd_sel_bg = "#2563eb"
    kbd_sel_fg = "#ffffff"
    close_hover = "#ef4444"

    root = tk.Tk()
    root.title("Handoff — 账号路由选择")
    root.configure(bg=outer_border)
    root.attributes("-topmost", True)
    root.overrideredirect(True)

    ico_path = BASE_DIR / "web" / "app.ico"
    if ico_path.exists():
        try:
            root.iconbitmap(str(ico_path))
        except Exception:
            pass

    visible_accounts = accounts[:9]
    width = 520

    # Drag support for frameless header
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
    shell = tk.Frame(root, bg=bg)
    shell.pack(fill="both", expand=True, padx=1, pady=1)

    # ── Header (Draggable) ────────────────────────────────────────────────────
    header = tk.Frame(shell, bg=header_bg, padx=20, pady=15)
    header.pack(fill="x")
    header.bind("<ButtonPress-1>", _start_drag)
    header.bind("<B1-Motion>", _on_drag)

    header_top = tk.Frame(header, bg=header_bg)
    header_top.pack(fill="x")
    header_top.bind("<ButtonPress-1>", _start_drag)
    header_top.bind("<B1-Motion>", _on_drag)

    brand_badge = _draw_rounded_badge(header_top, 32, header_bg, "#2563eb", "H", "#ffffff", font_size=13, radius=9)
    brand_badge.pack(side="left", padx=(0, 12))
    brand_badge.bind("<ButtonPress-1>", _start_drag)
    brand_badge.bind("<B1-Motion>", _on_drag)

    title_box = tk.Frame(header_top, bg=header_bg)
    title_box.pack(side="left", fill="x", expand=True)
    title_box.bind("<ButtonPress-1>", _start_drag)
    title_box.bind("<B1-Motion>", _on_drag)

    title_lbl = tk.Label(
        title_box,
        text="选择独立窗口打开登录链接",
        font=("Segoe UI", 12, "bold"),
        fg=text_primary,
        bg=header_bg,
        anchor="w",
    )
    title_lbl.pack(fill="x")
    title_lbl.bind("<ButtonPress-1>", _start_drag)
    title_lbl.bind("<B1-Motion>", _on_drag)

    host_row = tk.Frame(title_box, bg=header_bg)
    host_row.pack(fill="x", pady=(3, 0))
    host_row.bind("<ButtonPress-1>", _start_drag)
    host_row.bind("<B1-Motion>", _on_drag)

    host_pill = tk.Label(
        host_row,
        text=f" {host} ",
        font=("Consolas", 8, "bold"),
        fg=accent,
        bg=accent_bg,
        padx=5,
        pady=1,
    )
    host_pill.pack(side="left")

    close_btn = tk.Label(
        header_top,
        text="✕",
        font=("Segoe UI", 11),
        fg=text_secondary,
        bg=header_bg,
        width=3,
        cursor="hand2",
    )
    close_btn.pack(side="right", anchor="n")
    close_btn.bind("<Button-1>", _close_only)
    close_btn.bind("<Enter>", lambda _e: close_btn.configure(fg="#ffffff", bg=close_hover))
    close_btn.bind("<Leave>", lambda _e: close_btn.configure(fg=text_secondary, bg=header_bg))

    if redirect_uri:
        short_cb = redirect_uri if len(redirect_uri) <= 58 else redirect_uri[:55] + "..."
        cb_lbl = tk.Label(
            header,
            text=f"回调目标: {short_cb}",
            font=("Consolas", 8),
            fg=text_muted,
            bg=header_bg,
            anchor="w",
        )
        cb_lbl.pack(fill="x", pady=(8, 0))

    tk.Frame(shell, bg=divider, height=1).pack(fill="x")

    # ── Account Cards List ────────────────────────────────────────────────────
    body = tk.Frame(shell, bg=bg, padx=16, pady=14)
    body.pack(fill="both", expand=True)

    row_widgets: list[dict[str, Any]] = []
    selected_idx = {"value": 0 if visible_accounts else -1}

    def _apply_row_style(idx: int, mode: str) -> None:
        if idx < 0 or idx >= len(row_widgets):
            return
        w = row_widgets[idx]
        if mode == "selected":
            bg_c, bd_c, k_bg, k_fg = card_selected, card_border_sel, kbd_sel_bg, kbd_sel_fg
        elif mode == "hover":
            bg_c, bd_c, k_bg, k_fg = card_hover, card_border, kbd_bg, text_primary
        else:
            bg_c, bd_c, k_bg, k_fg = card_bg, card_border, kbd_bg, kbd_fg
        w["outer"].configure(bg=bd_c)
        for part in w["bg_parts"]:
            part.configure(bg=bg_c)
        w["avatar"].configure(bg=bg_c)
        w["kbd"].configure(bg=k_bg, fg=k_fg)

    def _set_selected(new_idx: int) -> None:
        if not visible_accounts:
            return
        old_idx = selected_idx["value"]
        new_idx = max(0, min(len(visible_accounts) - 1, new_idx))
        selected_idx["value"] = new_idx
        if 0 <= old_idx < len(row_widgets) and old_idx != new_idx:
            _apply_row_style(old_idx, "normal")
        _apply_row_style(new_idx, "selected")

    if not visible_accounts:
        tk.Label(
            body,
            text="暂无已保存的独立账号，请先在 Handoff 中添加账号。",
            font=("Segoe UI", 10),
            fg=text_secondary,
            bg=bg,
            pady=22,
        ).pack(fill="x")
    else:
        for i, acc in enumerate(visible_accounts):
            idx_num = i + 1
            label = str(acc.get("label") or "").strip() or str(acc.get("email") or "Account")
            email = str(acc.get("email") or "").strip()
            color = str(acc.get("color") or "#2563eb").strip() or "#2563eb"
            tags = acc.get("tags") or []
            pinned = bool(acc.get("pinned"))
            initial = label[0].upper() if label else "A"

            outer = tk.Frame(body, bg=card_border, padx=1, pady=1, cursor="hand2")
            outer.pack(fill="x", pady=(0, 8))

            inner = tk.Frame(outer, bg=card_bg, padx=12, pady=10, cursor="hand2")
            inner.pack(fill="both", expand=True)

            avatar = _draw_rounded_badge(inner, 36, card_bg, color, initial, "#ffffff", font_size=12, radius=10)
            avatar.pack(side="left", padx=(0, 12))

            info = tk.Frame(inner, bg=card_bg, cursor="hand2")
            info.pack(side="left", fill="x", expand=True)

            top_line = tk.Frame(info, bg=card_bg, cursor="hand2")
            top_line.pack(fill="x")

            name_lbl = tk.Label(
                top_line,
                text=label,
                font=("Segoe UI", 10, "bold"),
                fg=text_primary,
                bg=card_bg,
                anchor="w",
                cursor="hand2",
            )
            name_lbl.pack(side="left")

            bg_parts: list[Any] = [inner, info, top_line, name_lbl]

            if pinned:
                pin_lbl = tk.Label(
                    top_line,
                    text=" ★ 置顶",
                    font=("Segoe UI", 8, "bold"),
                    fg=pin_color,
                    bg=card_bg,
                    cursor="hand2",
                )
                pin_lbl.pack(side="left", padx=(4, 0))
                bg_parts.append(pin_lbl)

            if tags:
                tag_text = " · ".join(str(t) for t in tags[:2])
                tag_lbl = tk.Label(
                    top_line,
                    text=f"  {tag_text}",
                    font=("Segoe UI", 8),
                    fg=accent,
                    bg=card_bg,
                    cursor="hand2",
                )
                tag_lbl.pack(side="left", padx=(4, 0))
                bg_parts.append(tag_lbl)

            if email and email != label:
                email_lbl = tk.Label(
                    info,
                    text=email,
                    font=("Segoe UI", 8),
                    fg=text_secondary,
                    bg=card_bg,
                    anchor="w",
                    cursor="hand2",
                )
                email_lbl.pack(fill="x", pady=(2, 0))
                bg_parts.append(email_lbl)

            kbd = tk.Label(
                inner,
                text=f" {idx_num} ",
                font=("Consolas", 9, "bold"),
                fg=kbd_fg,
                bg=kbd_bg,
                padx=6,
                pady=3,
                cursor="hand2",
            )
            kbd.pack(side="right", padx=(10, 0))

            row_widgets.append(
                {
                    "outer": outer,
                    "bg_parts": bg_parts,
                    "avatar": avatar,
                    "kbd": kbd,
                    "acc_id": acc["id"],
                }
            )

            def _bind_row_events(widget: Any, row_i: int, aid: str) -> None:
                widget.bind("<Button-1>", lambda _e, a=aid: _choose_account(a))
                widget.bind(
                    "<Enter>",
                    lambda _e, r=row_i: _apply_row_style(r, "selected" if selected_idx["value"] == r else "hover"),
                )
                widget.bind(
                    "<Leave>",
                    lambda _e, r=row_i: _apply_row_style(r, "selected" if selected_idx["value"] == r else "normal"),
                )

            for w_item in [outer, avatar, kbd, *bg_parts]:
                _bind_row_events(w_item, i, acc["id"])

            root.bind(str(idx_num), lambda _e, aid=acc["id"]: _choose_account(aid))

        _set_selected(0)

    # ── Fallback Browser Action ───────────────────────────────────────────────
    fb_name = "Chrome" if fallback == "chrome" else "Edge"
    fb_outer = tk.Frame(body, bg=card_border, padx=1, pady=1, cursor="hand2")
    fb_outer.pack(fill="x", pady=(4, 0))

    fb_inner = tk.Frame(fb_outer, bg=header_bg, padx=14, pady=9, cursor="hand2")
    fb_inner.pack(fill="both", expand=True)

    fb_lbl = tk.Label(
        fb_inner,
        text=f"用日常默认浏览器 ({fb_name}) 直接打开",
        font=("Segoe UI", 9),
        fg=text_secondary,
        bg=header_bg,
        anchor="w",
        cursor="hand2",
    )
    fb_lbl.pack(side="left", fill="x", expand=True)

    fb_kbd = tk.Label(
        fb_inner,
        text=" 0 / Esc ",
        font=("Consolas", 8, "bold"),
        fg=text_muted,
        bg=kbd_bg,
        padx=5,
        pady=2,
        cursor="hand2",
    )
    fb_kbd.pack(side="right")

    def _fb_enter(_e: Any) -> None:
        fb_inner.configure(bg=card_hover)
        fb_lbl.configure(bg=card_hover, fg=text_primary)

    def _fb_leave(_e: Any) -> None:
        fb_inner.configure(bg=header_bg)
        fb_lbl.configure(bg=header_bg, fg=text_secondary)

    for w_fb in (fb_outer, fb_inner, fb_lbl, fb_kbd):
        w_fb.bind("<Button-1>", _choose_fallback)
        w_fb.bind("<Enter>", _fb_enter)
        w_fb.bind("<Leave>", _fb_leave)

    # ── Footer Shortcut Legend ────────────────────────────────────────────────
    footer = tk.Frame(shell, bg=header_bg, padx=16, pady=8)
    footer.pack(fill="x")
    tk.Label(
        footer,
        text="↑↓ 选择   ·   Enter 确认   ·   1-9 秒选   ·   0 / Esc 放行默认浏览器",
        font=("Segoe UI", 8),
        fg=text_muted,
        bg=header_bg,
    ).pack()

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
    root.bind("<Escape>", _choose_fallback)

    # Auto-measure exact height and center on screen
    root.update_idletasks()
    height = min(720, max(240, root.winfo_reqheight()))
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    x = max(20, (sw - width) // 2)
    y = max(20, (sh - height) // 2)
    root.geometry(f"{width}x{height}+{x}+{y}")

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
