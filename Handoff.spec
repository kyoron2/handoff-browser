# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Handoff (Windows --onedir --windowed bundle)."""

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
]

for pkg in ("pystray", "PIL", "webview", "cryptography"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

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
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

icon_path = project_root / "web" / "app.ico"

exe = EXE(
    pyz,
    a.scripts,
    [],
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

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Handoff",
)
