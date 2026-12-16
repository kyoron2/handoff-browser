# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Handoff (Windows --onedir bundle: GUI Handoff.exe + console handoff-cli.exe)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all

project_root = Path(SPECPATH).resolve()

datas = [
    (str(project_root / "web"), "web"),
    (str(project_root / "skills"), "skills"),
]
binaries = []
hiddenimports = [
    "hub",
    "hub.cli",
    "hub.dpapi",
    "hub.flclash",
    "hub.importer",
    "hub.launcher",
    "hub.mcp_proxy",
    "hub.mcp_server",
    "hub.playbooks",
    "hub.router",
    "hub.server",
    "hub.store",
    "hub.totp",
    "hub.tray",
    "hub.updater",
]

for pkg in ("pystray", "PIL", "webview", "cryptography"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden


def _is_redundant_asset(item) -> bool:
    """Filter out non-x64 platform runtimes and heavy unused optional codecs (e.g. PIL._avif)."""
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
    "distutils",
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

a_cli = Analysis(
    [str(project_root / "hub" / "cli.py")],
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
pyz_cli = PYZ(a_cli.pure, a_cli.zipped_data, cipher=block_cipher)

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

exe_cli = EXE(
    pyz_cli,
    a_cli.scripts,
    utf8_options,
    exclude_binaries=True,
    name="handoff-cli",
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
    exe_cli,
    a.binaries,
    a.zipfiles,
    a.datas,
    a_cli.binaries,
    a_cli.zipfiles,
    a_cli.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Handoff",
)
