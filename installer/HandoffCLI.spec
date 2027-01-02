# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Handoff standalone CLI (--onedir, cross-platform, zero GUI deps)."""

import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

project_root = Path(SPECPATH).resolve().parent

datas = [
    (str(project_root / "web"), "web"),
]
binaries = []
hiddenimports = [
    "hub",
    "hub.core",
    "hub.core.config",
    "hub.core.context",
    "hub.core.crypto",
    "hub.core.database",
    "hub.core.errors",
    "hub.core.app_factory",
    "hub.accounts",
    "hub.accounts.models",
    "hub.accounts.schemas",
    "hub.accounts.service",
    "hub.accounts.router",
    "hub.browser",
    "hub.browser.schemas",
    "hub.browser.proxy",
    "hub.browser.driver",
    "hub.browser.service",
    "hub.browser.router",
    "hub.ai",
    "hub.ai.models",
    "hub.ai.schemas",
    "hub.ai.guard_service",
    "hub.ai.playbook_service",
    "hub.ai.router",
    "hub.system",
    "hub.system.models",
    "hub.system.schemas",
    "hub.system.win_os",
    "hub.system.updater",
    "hub.system.backup",
    "hub.system.service",
    "hub.system.router",
    "hub.mcp",
    "hub.mcp.cdp_screenshot",
    "hub.mcp.core_tools",
    "hub.mcp.installer",
    "hub.mcp.playwright_pool",
    "hub.mcp.server",
    "hub.mcp.__main__",
    "hub.cli",
    "hub.cli.__main__",
    "hub.cli.parser",
    "hub.cli.output",
    "hub.cli.commands_accounts",
    "hub.cli.commands_resources",
    "hub.cli.commands_governance",
    "hub.cli.commands_system",
]

for pkg in ("cryptography", "fastapi", "uvicorn", "pydantic", "sqlalchemy", "psutil", "httpx", "mcp"):
    if pkg == "mcp":
        # mcp.cli 依赖可选的 typer，未安装时会在导入期直接 sys.exit(1) 导致打包中断。
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(
            pkg,
            filter_submodules=lambda name: name != "mcp.cli" and not name.startswith("mcp.cli."),
        )
    else:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

CLI_EXCLUDES = [
    "PyInstaller",
    "setuptools",
    "pkg_resources",
    "altgraph",
    "packaging",
    "pip",
    "wheel",
    "pytest",
    "webview",
    "pywebview",
    "pystray",
    "PIL",
    "Pillow",
    "tkinter",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "mcp.cli",
]

block_cipher = None

a = Analysis(
    [str(project_root / "hub" / "cli" / "__main__.py")],
    pathex=[str(project_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=CLI_EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

icon_path = project_root / "web" / "app.ico"
utf8_options = [("X utf8", None, "OPTION")]

exe = EXE(
    pyz,
    a.scripts,
    utf8_options,
    exclude_binaries=True,
    name="handoff",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(icon_path) if (sys.platform == "win32" and icon_path.exists()) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="handoff-cli",
)
