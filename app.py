"""Entry point for Handoff (Native Windows WebView2 Desktop App + System Tray)."""

from __future__ import annotations

import argparse
import json
import re
import socket
import sys
import threading
import urllib.request
import webbrowser
from typing import Any

from hub.launcher import BrowserLauncher
from hub.server import DEFAULT_HOST, DEFAULT_PORT, WEB_DIR, create_server
from hub.store import DATA_DIR, VaultStore

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _probe_handoff_health(host: str, port: int) -> dict[str, Any] | None:
    """Return `/api/health` JSON if the listener on host:port is a Handoff instance, else None."""
    try:
        with _NO_PROXY_OPENER.open(f"http://{host}:{port}/api/health", timeout=0.8) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if isinstance(data, dict) and data.get("app") == "handoff":
                return data
    except Exception:
        return None
    return None


def _find_next_free_port(host: str, start_port: int, max_offset: int = 20) -> int:
    for offset in range(1, max_offset + 1):
        cand = start_port + offset
        if not _port_in_use(host, cand):
            return cand
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def _reconcile_windows_integrations() -> None:
    """Keep Windows autostart shortcut and HKCU browser router aligned with current executable path."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    try:
        from hub.server import is_autostart_enabled, set_autostart

        if is_autostart_enabled():
            set_autostart(True)
    except Exception:
        pass
    try:
        from hub.router import is_router_registered, register_as_browser

        if is_router_registered():
            register_as_browser(open_settings=False)
    except Exception:
        pass


def _set_webview2_memory_level(win: Any, low: bool) -> None:
    """Best-effort hint to EdgeWebView2 to drop memory target level & suspend when hidden to tray."""
    try:
        native = getattr(win, "native", None)
        browser = getattr(native, "browser", None) or getattr(native, "webview", None) or getattr(win, "_browser", None)
        wv = getattr(browser, "webview", None) or browser
        core = getattr(wv, "CoreWebView2", None) or getattr(wv, "core_webview2", None)
        if core is None:
            return
        try:
            from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel  # type: ignore[import-not-found]

            core.MemoryUsageTargetLevel = (
                CoreWebView2MemoryUsageTargetLevel.Low if low else CoreWebView2MemoryUsageTargetLevel.Normal
            )
        except Exception:
            if hasattr(core, "MemoryUsageTargetLevel"):
                core.MemoryUsageTargetLevel = 1 if low else 0
        if low and hasattr(core, "TrySuspendAsync"):
            core.TrySuspendAsync()
    except Exception:
        pass


_TOKEN_META_RE = re.compile(r'<meta\s+name="handoff-token"\s+content="([^"]+)"', re.IGNORECASE)


def _notify_existing_instance_show(host: str, port: int) -> bool:
    """Ask an already-running native desktop instance to restore & show its main window."""
    try:
        token = ""
        with _NO_PROXY_OPENER.open(f"http://{host}:{port}/", timeout=2.0) as page_resp:
            html_body = page_resp.read().decode("utf-8", errors="ignore")
            m = _TOKEN_META_RE.search(html_body)
            if m:
                token = m.group(1)
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Handoff-Token"] = token
        req = urllib.request.Request(
            f"http://{host}:{port}/api/window/show",
            data=b"{}",
            headers=headers,
            method="POST",
        )
        with _NO_PROXY_OPENER.open(req, timeout=2.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def main() -> None:
    # Self-contained frozen/CLI sub-modes (so Handoff.exe works directly for MCP, CLI & OAuth routing)
    from hub.cli import CLI_SUBCOMMANDS, _ensure_utf8_stdio, main as cli_main

    if len(sys.argv) >= 2 and sys.argv[1] in CLI_SUBCOMMANDS:
        raise SystemExit(cli_main(sys.argv[1:]))

    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Handoff — Isolated Browser & Agent Bridge")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Localhost IPC port (default: 18420)")
    parser.add_argument("--route-url", default="", help="Route an OAuth/HTTP URL via Handoff account picker and exit")
    parser.add_argument("--test", action="store_true", help="Force showing the OAuth picker popup with --route-url")
    parser.add_argument("--start-minimized", action="store_true", help="启动时静默隐藏到系统托盘（适合开机自启）")
    parser.add_argument("--no-window", action="store_true", help="无原生窗口模式（仅后台 HTTP 服务，适合脚本/QA）")
    parser.add_argument("--no-tray", action="store_true", help="不启动系统托盘图标")
    parser.add_argument("--browser", action="store_true", help="改用系统默认浏览器打开界面（旧模式）")
    parser.add_argument("--no-browser", action="store_true", help="兼容参数：不自动打开浏览器")
    args = parser.parse_args()

    if args.route_url:
        from hub.router import route_url

        route_url(args.route_url, force_picker=bool(args.test))
        return

    active_port = args.port

    # Single-instance check: distinguish Handoff vs unrelated software occupying the port
    if _port_in_use(DEFAULT_HOST, active_port):
        health = _probe_handoff_health(DEFAULT_HOST, active_port)
        if health is not None:
            if not args.start_minimized and not args.no_window:
                url = f"http://{DEFAULT_HOST}:{active_port}"
                if args.browser:
                    webbrowser.open(url)
                    return
                if _notify_existing_instance_show(DEFAULT_HOST, active_port):
                    return
            else:
                return
        # Port is occupied by an unrelated app (or an unresponsive legacy instance): pick next free port
        active_port = _find_next_free_port(DEFAULT_HOST, active_port)

    url = f"http://{DEFAULT_HOST}:{active_port}"

    if not args.no_window:
        threading.Thread(target=_reconcile_windows_integrations, daemon=True).start()

    store = VaultStore()
    launcher = BrowserLauncher(store)

    state: dict[str, Any] = {
        "tray": None,
        "window": None,
        "quitting": False,
        "server": None,
    }

    def on_accounts_changed() -> None:
        tray = state.get("tray")
        if tray is not None:
            tray.refresh_menu()

    def show_window() -> None:
        win = state.get("window")
        if win is not None:
            try:
                _set_webview2_memory_level(win, low=False)
                if state.get("unloaded"):
                    state["unloaded"] = False
                    win.load_url(url)
                win.show()
                win.restore()
            except Exception:
                pass
        elif args.browser:
            webbrowser.open(url)

    def quit_app() -> None:
        state["quitting"] = True
        win = state.get("window")
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        tray = state.get("tray")
        if tray is not None:
            tray.stop()
        srv = state.get("server")
        if srv is not None:
            threading.Thread(target=srv.shutdown, daemon=True).start()

    def pick_folder(initial_dir: str = "") -> str:
        win = state.get("window")
        if win is not None:
            try:
                import webview

                dlg_type = getattr(getattr(webview, "FileDialog", None), "FOLDER", getattr(webview, "FOLDER_DIALOG", 20))
                res = win.create_file_dialog(dlg_type, directory=initial_dir or "")
                if res and isinstance(res, (list, tuple)) and res[0]:
                    return str(res[0])
                if isinstance(res, str):
                    return res
                return ""
            except Exception:
                pass
        from hub.server import _pick_folder_fallback

        return _pick_folder_fallback(initial_dir)

    server = create_server(
        store,
        launcher,
        host=DEFAULT_HOST,
        port=active_port,
        on_accounts_changed=on_accounts_changed,
        on_show_window=show_window,
        on_pick_folder=pick_folder,
        on_quit=quit_app,
    )
    state["server"] = server
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    # ── Native Windows WebView2 Desktop App Mode (default) ────────────────────
    if not args.no_window and not args.browser:
        import webview

        webview.settings["ALLOW_DOWNLOADS"] = True

        if not args.no_tray:
            from hub.tray import TrayController

            tray = TrayController(
                store=store,
                launcher=launcher,
                dashboard_url=url,
                on_quit=quit_app,
                on_open_window=show_window,
            )
            state["tray"] = tray
            tray.run_detached()

        initial_url = "about:blank" if args.start_minimized else url
        state["unloaded"] = bool(args.start_minimized)
        win = webview.create_window(
            "Handoff — Isolated Browser & Agent Bridge",
            initial_url,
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
                _set_webview2_memory_level(win, low=True)
            except Exception:
                pass
            return False

        if win is not None:
            win.events.closing += _on_closing

        ico_path = WEB_DIR / "app.ico"
        storage_dir = DATA_DIR / "webview"
        storage_dir.mkdir(parents=True, exist_ok=True)
        webview_failed = False
        try:
            start_kwargs: dict[str, Any] = {
                "icon": str(ico_path) if ico_path.exists() else None,
                "private_mode": False,
                "storage_path": str(storage_dir),
            }
            if sys.platform == "win32":
                start_kwargs["gui"] = "edgechromium"
            webview.start(**start_kwargs)
        except Exception as exc:
            webview_failed = True
            state["window"] = None
            print(f"[Handoff] WebView2 不可用（{exc}），已自动降级为系统浏览器模式：{url}")
            if not args.start_minimized:
                webbrowser.open(url)
        finally:
            if not webview_failed:
                state["quitting"] = True
                tray = state.get("tray")
                if tray is not None:
                    tray.stop()
                server.shutdown()
        if not webview_failed:
            return
        # Fall through to keep HTTP server + tray alive in degraded browser mode
        if args.no_tray:
            try:
                server_thread.join()
            except KeyboardInterrupt:
                server.shutdown()
            return
        try:
            server_thread.join()
        except KeyboardInterrupt:
            quit_app()
        return

    # ── Headless Server / Legacy Browser Mode (--no-window / --browser) ───────
    if args.browser and not args.no_browser:
        webbrowser.open(url)

    if args.no_tray:
        print(f"Handoff running at {url} (Ctrl+C to stop)")
        try:
            server_thread.join()
        except KeyboardInterrupt:
            server.shutdown()
        return

    from hub.tray import TrayController

    tray = TrayController(
        store=store,
        launcher=launcher,
        dashboard_url=url,
        on_quit=server.shutdown,
        on_open_window=show_window if args.browser else None,
    )
    state["tray"] = tray
    tray.run()


if __name__ == "__main__":
    main()
