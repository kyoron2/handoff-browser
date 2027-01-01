"""Handoff 原生桌面入口：单实例检测、后台 Uvicorn(FastAPI) 与主线程 pywebview + 托盘。"""

from __future__ import annotations

import argparse
import os
import re
import socket
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from hub.core.app_factory import AppContext, create_app
from hub.core.config import BASE_DIR, WEB_DIR, resolve_data_dir
from hub.system.win_os import is_autostart_enabled, is_router_registered, register_as_browser, set_autostart

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18420
_TOKEN_META_RE = re.compile(r'<meta\s+name="handoff-token"\s+content="([^"]+)"', re.IGNORECASE)


def _port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def _probe_handoff_health(host: str, port: int) -> dict[str, Any] | None:
    try:
        with httpx.Client(trust_env=False, timeout=0.8) as client:
            resp = client.get(f"http://{host}:{port}/api/health")
            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, dict) and data.get("app") == "handoff" else None
    except (httpx.HTTPError, ValueError):
        return None
    return None


def _notify_existing_show(host: str, port: int) -> bool:
    try:
        with httpx.Client(trust_env=False, timeout=2.0) as client:
            html_resp = client.get(f"http://{host}:{port}/")
            m = _TOKEN_META_RE.search(html_resp.text)
            headers = {"X-Handoff-Token": m.group(1)} if m else {}
            resp = client.post(f"http://{host}:{port}/api/window/show", json={}, headers=headers)
            return resp.status_code == 200
    except httpx.HTTPError:
        return False


def _find_free_port(host: str, start: int) -> int:
    for offset in range(1, 21):
        if not _port_in_use(host, start + offset):
            return start + offset
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def _reconcile_windows_integrations() -> None:
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    if is_autostart_enabled():
        set_autostart(True)
    if is_router_registered():
        register_as_browser(open_settings=False)
    try:
        from hub.mcp.installer import cleanup_legacy_v1_artifacts

        cleanup_legacy_v1_artifacts()
    except Exception:
        return


def _ensure_stdio() -> None:
    """在 PyInstaller 无控制台模式（console=False）下兜底 stdout/stderr，避免 NoneType.isatty() 崩溃。"""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _build_uvicorn_config(app: Any, host: str, port: int) -> uvicorn.Config:
    """构建后台 Uvicorn 配置，关闭依赖 tty 的默认彩色日志格式化器。"""
    return uvicorn.Config(app, host=host, port=port, log_level="warning", log_config=None)


def _missing_desktop_deps(*, need_webview: bool, need_tray: bool) -> list[str]:
    """检查桌面 GUI 可选依赖是否已安装，避免缺少 [desktop] extra 时抛出原始 ImportError。"""
    missing: list[str] = []
    if need_webview:
        try:
            import webview  # noqa: F401
        except ImportError:
            missing.append("pywebview")
    if need_tray:
        try:
            import pystray  # noqa: F401
        except ImportError:
            missing.append("pystray")
        try:
            import PIL  # noqa: F401
        except ImportError:
            missing.append("Pillow")
    return missing


def _print_missing_desktop_hint(missing: list[str]) -> None:
    print(
        f"缺少桌面 GUI 可选依赖（{', '.join(missing)}）。\n"
        '请先安装桌面组件：pip install "handoff-browser[desktop]"\n'
        "或直接启动跨平台浏览器控制台：handoff web",
        file=sys.stderr,
    )


def run_desktop(argv: list[str] | None = None, *, db_path: Path | None = None) -> int:
    """启动 Handoff 桌面应用主流程。"""
    _ensure_stdio()
    parser = argparse.ArgumentParser(description="Handoff — Isolated Browser & Agent Bridge")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--route-url", default="")
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--start-minimized", action="store_true")
    parser.add_argument("--no-window", action="store_true")
    parser.add_argument("--no-tray", action="store_true")
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args(argv)

    if args.route_url:
        from hub.desktop.router_picker import route_url

        route_url(args.route_url, force_picker=bool(args.test))
        return 0

    need_webview = not args.no_window and not args.browser
    need_tray = not args.no_tray
    missing_deps = _missing_desktop_deps(need_webview=need_webview, need_tray=need_tray)
    if missing_deps:
        _print_missing_desktop_hint(missing_deps)
        return 1

    os.environ["HANDOFF_INSIDE_DESKTOP"] = "1"
    active_port = args.port
    if _port_in_use(DEFAULT_HOST, active_port):
        if _probe_handoff_health(DEFAULT_HOST, active_port) is not None:
            if not args.start_minimized and not args.no_window:
                if args.browser:
                    webbrowser.open(f"http://{DEFAULT_HOST}:{active_port}")
                else:
                    _notify_existing_show(DEFAULT_HOST, active_port)
            return 0
        active_port = _find_free_port(DEFAULT_HOST, active_port)

    url = f"http://{DEFAULT_HOST}:{active_port}"
    if not args.no_window:
        threading.Thread(target=_reconcile_windows_integrations, daemon=True).start()

    state: dict[str, Any] = {"tray": None, "window": None, "quitting": False, "server": None}

    def on_accounts_changed() -> None:
        tray = state.get("tray")
        if tray is not None:
            tray.refresh_menu()

    def show_window() -> None:
        win = state.get("window")
        if win is not None:
            try:
                win.show()
                win.restore()
            except Exception:
                return
        elif args.browser:
            webbrowser.open(url)

    def pick_folder(initial_dir: str = "") -> str:
        win = state.get("window")
        if win is not None:
            try:
                import webview

                dlg = getattr(getattr(webview, "FileDialog", None), "FOLDER", getattr(webview, "FOLDER_DIALOG", 20))
                res = win.create_file_dialog(dlg, directory=initial_dir or "")
                if res and isinstance(res, (list, tuple)) and res[0]:
                    return str(res[0])
                return res if isinstance(res, str) else ""
            except Exception:
                return ""
        return ""

    resolved_db: Path | None = Path(db_path) if db_path is not None else None
    if resolved_db is None:
        env_data_dir = os.environ.get("HANDOFF_DATA_DIR", "").strip()
        if env_data_dir:
            resolved_db = resolve_data_dir(BASE_DIR, env_value=env_data_dir) / "vault.db"

    ctx = AppContext.build(
        db_path=resolved_db,
        on_accounts_changed=on_accounts_changed,
        on_show_window=show_window,
        on_pick_folder=pick_folder,
    )
    app = create_app(ctx=ctx)
    uv_config = _build_uvicorn_config(app, DEFAULT_HOST, active_port)
    uv_server = uvicorn.Server(uv_config)
    state["server"] = uv_server

    server_thread = threading.Thread(target=uv_server.run, daemon=True)
    server_thread.start()

    def quit_app() -> None:
        state["quitting"] = True
        uv_server.should_exit = True
        if state.get("window") is not None:
            try:
                state["window"].destroy()
            except Exception:
                return
        if state.get("tray") is not None:
            state["tray"].stop()

    if not args.no_window and not args.browser:
        try:
            import webview
        except ImportError:
            quit_app()
            _print_missing_desktop_hint(["pywebview"])
            return 1

        webview.settings["ALLOW_DOWNLOADS"] = True
        if not args.no_tray:
            try:
                from hub.desktop.tray import TrayController
            except ImportError:
                quit_app()
                _print_missing_desktop_hint(["pystray", "Pillow"])
                return 1

            tray = TrayController(ctx.accounts, ctx.browser, url, on_quit=quit_app, on_open_window=show_window)
            state["tray"] = tray
            tray.run_detached()

        win = webview.create_window(
            "Handoff — Isolated Browser & Agent Bridge",
            "about:blank" if args.start_minimized else url,
            width=1240,
            height=820,
            min_size=(960, 640),
            background_color="#0b0f19",
            hidden=bool(args.start_minimized),
            text_select=True,
        )
        state["window"] = win

        def _on_closing() -> bool:
            if state["quitting"] or args.no_tray:
                return True
            try:
                win.hide()
            except Exception:
                return True
            return False

        if win is not None:
            win.events.closing += _on_closing

        storage_dir = ctx.db.data_dir / "webview"
        storage_dir.mkdir(parents=True, exist_ok=True)
        ico = WEB_DIR / "app.ico"
        try:
            kwargs: dict[str, Any] = {
                "icon": str(ico) if ico.exists() else None,
                "private_mode": False,
                "storage_path": str(storage_dir),
            }
            if sys.platform == "win32":
                kwargs["gui"] = "edgechromium"
            webview.start(**kwargs)
        finally:
            quit_app()
        return 0

    if args.browser:
        webbrowser.open(url)
    if args.no_tray:
        try:
            server_thread.join()
        except KeyboardInterrupt:
            uv_server.should_exit = True
        return 0

    try:
        from hub.desktop.tray import TrayController
    except ImportError:
        quit_app()
        _print_missing_desktop_hint(["pystray", "Pillow"])
        return 1

    tray = TrayController(ctx.accounts, ctx.browser, url, on_quit=quit_app, on_open_window=show_window if args.browser else None)
    state["tray"] = tray
    tray.run()
    return 0
