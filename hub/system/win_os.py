"""Windows 系统集成工具：HKCU OAuth 默认浏览器注册表、开机自启与文件夹弹窗。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from hub.core.config import BASE_DIR

if sys.platform == "win32":
    import winreg
else:
    winreg = None  # type: ignore[assignment]

PROG_ID = "GoogleAccountHubURL"
APP_KEY_NAME = "GoogleAccountHub"
APP_DISPLAY_NAME = "Handoff"
CAPABILITIES_PATH = rf"Software\Clients\StartMenuInternet\{APP_KEY_NAME}\Capabilities"
SAMPLE_OAUTH_TEST_URL = (
    "https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fmyaccount.google.com%2F"
)
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def resolve_frozen_gui_exe(executable: str | None = None) -> Path:
    """打包环境下定位 GUI 主程序 Handoff.exe（即使从 handoff-mcp.exe 调用）。"""
    exe_path = Path(executable if executable is not None else sys.executable).resolve()
    gui_sibling = exe_path.parent / ("Handoff.exe" if os.name == "nt" else "Handoff")
    return gui_sibling if gui_sibling.exists() else exe_path


def _find_pythonw() -> str:
    venv_pyw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pyw.exists():
        return str(venv_pyw)
    sib_pyw = Path(sys.executable).with_name("pythonw.exe")
    return str(sib_pyw) if sib_pyw.exists() else sys.executable


def router_command(frozen: bool | None = None, executable: str | None = None) -> str:
    """生成写入 HKCU 注册表的 OAuth 链接路由命令行。"""
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if is_frozen:
        return f'"{resolve_frozen_gui_exe(executable)}" --route-url "%1"'
    return f'"{_find_pythonw()}" "{BASE_DIR / "app.py"}" --route-url "%1"'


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
    except OSError:
        return


def is_router_registered() -> bool:
    """检查当前用户是否已注册 Handoff 为可选 Windows 浏览器。"""
    if os.name != "nt" or winreg is None:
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
    if os.name == "nt":
        os.startfile("ms-settings:defaultapps")  # type: ignore[attr-defined]


def register_as_browser(open_settings: bool = False) -> dict[str, Any]:
    """在 HKCU 注册 Handoff 为 HTTP/HTTPS 默认浏览器候选（无需管理员权限）。"""
    if os.name != "nt" or winreg is None:
        raise RuntimeError("OAuth 默认浏览器路由仅支持 Windows")
    cmd = router_command()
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
        winreg.SetValueEx(k, "ApplicationDescription", 0, winreg.REG_SZ, "Route OAuth URLs to isolated Handoff profiles.")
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
        except OSError:
            opened = False
    return {
        "ok": True,
        "router_registered": True,
        "opened_settings": opened,
        "command": cmd,
        "message": "已注册为 Windows 系统浏览器选项，可在默认应用中选择 Handoff",
    }


def unregister_as_browser() -> dict[str, Any]:
    """清理 HKCU 下创建的默认浏览器路由注册表项。"""
    if os.name == "nt" and winreg is not None:
        _delete_key_tree(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROG_ID}")
        _delete_key_tree(winreg.HKEY_CURRENT_USER, rf"Software\Clients\StartMenuInternet\{APP_KEY_NAME}")
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\RegisteredApplications", 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, APP_KEY_NAME)
        except OSError:
            return {"ok": True, "router_registered": False, "message": "已取消系统浏览器注册"}
    return {"ok": True, "router_registered": False, "message": "已取消系统浏览器注册"}


def launch_test_picker(url: str = "") -> dict[str, Any]:
    """以独立子进程启动 OAuth 账号选择预览弹窗。"""
    target = (url or "").strip() or SAMPLE_OAUTH_TEST_URL
    if getattr(sys, "frozen", False):
        cmd = [str(resolve_frozen_gui_exe()), "--route-url", target, "--test"]
    else:
        cmd = [_find_pythonw(), str(BASE_DIR / "app.py"), "--route-url", target, "--test"]
    subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0), close_fds=True)
    return {"ok": True, "message": "已弹出 OAuth 路由测试选择器", "url": target}


def startup_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Handoff.lnk"


def is_autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    return startup_shortcut_path().is_file()


def set_autostart(enabled: bool) -> dict[str, Any]:
    """配置或取消 Windows 开机静默自启快捷方式。"""
    if os.name != "nt":
        return {"ok": False, "enabled": False, "autostart": False, "error": "仅支持 Windows"}
    lnk = startup_shortcut_path()
    if not enabled:
        if lnk.is_file():
            lnk.unlink(missing_ok=True)
        return {"ok": True, "enabled": False, "autostart": False}
    lnk.parent.mkdir(parents=True, exist_ok=True)
    if getattr(sys, "frozen", False):
        target = str(resolve_frozen_gui_exe())
        args = "--start-minimized"
        work_dir = str(Path(target).parent)
    else:
        target = _find_pythonw()
        args = f'"{BASE_DIR / "app.py"}" --start-minimized'
        work_dir = str(BASE_DIR)

    def _psq(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut({_psq(str(lnk))}); "
        f"$s.TargetPath = {_psq(target)}; "
        f"$s.Arguments = {_psq(args)}; "
        f"$s.WorkingDirectory = {_psq(work_dir)}; "
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False, creationflags=_CREATE_NO_WINDOW)
    is_on = lnk.is_file()
    return {"ok": True, "enabled": is_on, "autostart": is_on}


def create_account_desktop_shortcut(
    *,
    account_id: str,
    label: str,
    app_mode: bool = False,
    data_dir: Path | None = None,
    desktop_dir: Path | None = None,
) -> dict[str, Any]:
    """为单个独立窗口创建 Windows 桌面快捷方式（.lnk）。"""
    if os.name != "nt":
        raise RuntimeError("桌面快捷方式仅支持 Windows")
    import re

    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (label or account_id).strip())[:48] or account_id
    desk = (desktop_dir if desktop_dir is not None else (Path.home() / "Desktop")).resolve()
    desk.mkdir(parents=True, exist_ok=True)
    lnk = desk / f"Handoff - {safe_name}.lnk"

    mode_flag = " --app" if app_mode else ""
    dir_flag = f' --data-dir "{data_dir}"' if data_dir is not None else ""
    if getattr(sys, "frozen", False):
        target = str(resolve_frozen_gui_exe())
        args = f'--launch "{account_id}"{mode_flag}'
        work_dir = str(Path(target).parent)
    else:
        target = _find_pythonw()
        args = f'-m hub.cli{dir_flag} open "{account_id}" --clean{mode_flag}'
        work_dir = str(BASE_DIR)

    def _psq(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut({_psq(str(lnk))}); "
        f"$s.TargetPath = {_psq(target)}; "
        f"$s.Arguments = {_psq(args)}; "
        f"$s.WorkingDirectory = {_psq(work_dir)}; "
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False, creationflags=_CREATE_NO_WINDOW)
    if not lnk.is_file():
        raise RuntimeError("未能创建桌面快捷方式文件")
    return {"ok": True, "path": str(lnk), "account_id": account_id}


def open_folder_in_explorer(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(folder))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def pick_folder_fallback(initial_dir: str = "") -> str:
    """无原生 WebView 窗口回调时的 Tkinter 目录选择兜底。"""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(initialdir=initial_dir or str(Path.home()))
        root.destroy()
        return str(selected or "")
    except Exception:
        return ""
