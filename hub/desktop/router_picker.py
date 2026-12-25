"""Windows OAuth 默认浏览器路由选择器弹窗（Tkinter 轻量瞬时进程）。"""

from __future__ import annotations

import subprocess
from typing import Any

from hub.browser.driver import detect_browsers, validate_browser_url
from hub.core.app_factory import AppContext
from hub.system.schemas import DEFAULT_SETTINGS
from hub.system.service import url_matches_patterns


def open_in_fallback_browser(url: str, fallback: str = "edge") -> dict[str, Any]:
    """在系统日常 Edge/Chrome（无隔离目录）中直通打开普通链接。"""
    safe_url = validate_browser_url(url)
    browsers = detect_browsers()
    key = "chrome" if (fallback or "").strip().lower() == "chrome" else "edge"
    exe = browsers.get(key) or browsers.get("edge") or browsers.get("chrome")
    if not exe:
        raise RuntimeError("未在系统中找到 Edge 或 Chrome 浏览器")
    proc = subprocess.Popen(
        [exe, "--", safe_url],
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        close_fds=True,
    )
    return {"ok": True, "browser": key, "pid": proc.pid, "url": safe_url}


def show_picker_popup(url: str, ctx: AppContext, fallback: str = "edge") -> None:
    """弹出置顶账号选择器，供用户在多账号间一键选择打开 OAuth 链接的独立窗口。"""
    import tkinter as tk

    accounts = ctx.accounts.list_accounts()
    root = tk.Tk()
    root.title("Handoff — 选择独立窗口")
    root.attributes("-topmost", True)
    root.configure(bg="#0f172a")
    root.resizable(False, False)

    header = tk.Label(root, text="选择要打开此登录链接的独立窗口", fg="#f8fafc", bg="#0f172a", font=("Segoe UI", 11, "bold"))
    header.pack(padx=18, pady=(14, 4), anchor="w")
    sub = tk.Label(root, text=url[:84] + ("…" if len(url) > 84 else ""), fg="#94a3b8", bg="#0f172a", font=("Segoe UI", 8))
    sub.pack(padx=18, pady=(0, 10), anchor="w")

    def _choose_account(aid: str) -> None:
        root.destroy()
        ctx.browser.launch(aid, mode="normal", target_url=url, enable_cdp=False)

    def _choose_fallback() -> None:
        root.destroy()
        open_in_fallback_browser(url, fallback=fallback)

    for idx, acc in enumerate(accounts[:9], start=1):
        text = f"[{idx}]  {acc['label']}" + (f"  ({acc['email']})" if acc["email"] else "")
        btn = tk.Button(
            root,
            text=text,
            anchor="w",
            bg="#1e293b",
            fg="#f1f5f9",
            activebackground="#2563eb",
            activeforeground="#ffffff",
            relief="flat",
            padx=12,
            pady=7,
            font=("Segoe UI", 9),
            command=lambda aid=acc["id"]: _choose_account(aid),
        )
        btn.pack(fill="x", padx=18, pady=3)
        root.bind(str(idx), lambda _e, aid=acc["id"]: _choose_account(aid))

    fb_label = "Chrome" if fallback == "chrome" else "Edge"
    fb_btn = tk.Button(
        root,
        text=f"[0]  改用日常 {fb_label} 打开",
        anchor="w",
        bg="#0f172a",
        fg="#94a3b8",
        activebackground="#334155",
        activeforeground="#ffffff",
        relief="flat",
        padx=12,
        pady=7,
        font=("Segoe UI", 9),
        command=_choose_fallback,
    )
    fb_btn.pack(fill="x", padx=18, pady=(8, 14))
    root.bind("0", lambda _e: _choose_fallback())
    root.bind("<Escape>", lambda _e: root.destroy())

    root.update_idletasks()
    w, h = max(380, root.winfo_reqwidth()), root.winfo_reqheight()
    x = max(20, (root.winfo_screenwidth() - w) // 2)
    y = max(20, (root.winfo_screenheight() - h) // 2)
    root.geometry(f"{w}x{h}+{x}+{y}")
    root.focus_force()
    root.mainloop()


def route_url(url: str, *, force_picker: bool = False) -> dict[str, Any]:
    """按规则路由外部链接：命中 OAuth 规则弹账号选择器，否则直通默认浏览器。"""
    safe_url = validate_browser_url(url)
    ctx = AppContext.build()
    settings = ctx.system.get_settings()
    patterns = settings.get("router_patterns", DEFAULT_SETTINGS["router_patterns"])
    fallback = settings.get("router_fallback_browser", "edge")
    if force_picker or url_matches_patterns(safe_url, patterns):
        show_picker_popup(safe_url, ctx, fallback=fallback)
        return {"ok": True, "routed": "picker", "url": safe_url}
    return open_in_fallback_browser(safe_url, fallback=fallback)
