# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Handoff (Windows --onedir bundle: GUI Handoff.exe + stdio handoff-mcp.exe)."""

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
    "hub.desktop",
    "hub.desktop.main",
    "hub.desktop.tray",
    "hub.desktop.router_picker",
]

for pkg in ("pystray", "PIL", "webview", "cryptography", "fastapi", "uvicorn", "pydantic", "sqlalchemy", "psutil", "httpx", "mcp"):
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


def _is_redundant_asset(item) -> bool:
    joined = " ".join(str(x) for x in item[:2]).replace("\\", "/").lower()
    for bad in (
        "webview/platforms/android",
        "webview/platforms/cocoa",
        "webview/platforms/gtk",
        "webview/platforms/qt",
        "/win-arm64/",
        "/win-x86/",
        "/arm64/",
        "pil/_avif",
        "_avif",
    ):
        if bad in joined:
            return True
    return False


datas = [d for d in datas if not _is_redundant_asset(d)]
binaries = [b for b in binaries if not _is_redundant_asset(b)]
hiddenimports = [h for h in hiddenimports if "_avif" not in h and not h.startswith("PIL.ImageQt")]

COMMON_EXCLUDES = [
    "PyInstaller",
    "setuptools",
    "pkg_resources",
    "altgraph",
    "packaging",
    "pip",
    "wheel",
    "pytest",
    "PIL._avif",
    "PIL.ImageQt",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "mcp.cli",
]

block_cipher = None

a = Analysis(
    [str(project_root / "app.py")],
    pathex=[str(project_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=COMMON_EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

a_mcp = Analysis(
    [str(project_root / "hub" / "mcp" / "__main__.py")],
    pathex=[str(project_root)],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=COMMON_EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
pyz_mcp = PYZ(a_mcp.pure, a_mcp.zipped_data, cipher=block_cipher)

icon_path = project_root / "web" / "app.ico"
utf8_options = [("X utf8", None, "OPTION")]

exe = EXE(
    pyz,
    a.scripts,
    utf8_options,
    exclude_binaries=True,
    name="Handoff",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(icon_path) if icon_path.exists() else None,
)

exe_mcp = EXE(
    pyz_mcp,
    a_mcp.scripts,
    utf8_options,
    exclude_binaries=True,
    name="handoff-mcp",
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
    icon=str(icon_path) if icon_path.exists() else None,
)

coll = COLLECT(
    exe,
    exe_mcp,
    a.binaries,
    a.zipfiles,
    a.datas,
    a_mcp.binaries,
    a_mcp.zipfiles,
    a_mcp.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Handoff",
)
