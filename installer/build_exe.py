"""One-click Windows .exe PyInstaller build helper for Handoff (Handoff.exe + handoff-mcp.exe)."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

INSTALLER_DIR = Path(__file__).resolve().parent
ROOT_DIR = INSTALLER_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
SPEC_FILE = INSTALLER_DIR / "Handoff.spec"
ISS_FILE = INSTALLER_DIR / "Handoff.iss"
DIST_DIR = ROOT_DIR / "dist"
BUILD_DIR = ROOT_DIR / "build"
APP_NAME = "Handoff"
COLLECT_PACKAGES = (
    "pystray",
    "PIL",
    "webview",
    "cryptography",
    "fastapi",
    "uvicorn",
    "pydantic",
    "sqlalchemy",
    "psutil",
    "httpx",
    "mcp",
)


def build_pyinstaller_command(use_spec: bool = True, clean: bool = False) -> list[str]:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm"]
    if clean:
        cmd.append("--clean")
    if use_spec and SPEC_FILE.exists():
        cmd.append(str(SPEC_FILE))
        return cmd
    sep = ";" if sys.platform == "win32" else ":"
    cmd.extend(["--onedir", "--windowed", "--name", APP_NAME, "--icon", str(ROOT_DIR / "web" / "app.ico"), "--add-data", f"{ROOT_DIR / 'web'}{sep}web"])
    for pkg in COLLECT_PACKAGES:
        cmd.extend(["--collect-all", pkg])
    cmd.append(str(ROOT_DIR / "app.py"))
    return cmd


def create_release_zip(bundle_dir: Path, zip_path: Path) -> Path:
    if not bundle_dir.exists():
        raise FileNotFoundError(f"Bundle directory not found: {bundle_dir}")
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(bundle_dir.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(bundle_dir))
    return zip_path


def write_portable_shortcut_helper(bundle_dir: Path) -> Path:
    bat_path = bundle_dir / "创建桌面快捷方式.bat"
    content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "setlocal\r\n"
        "set \"DIR=%~dp0\"\r\n"
        "set \"TARGET=%DIR%Handoff.exe\"\r\n"
        "if not exist \"%TARGET%\" (\r\n"
        "  echo 未找到 Handoff.exe，请在本程序目录内运行此脚本。\r\n"
        "  pause\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
        "powershell -NoProfile -ExecutionPolicy Bypass -Command \""
        "$ws = New-Object -ComObject WScript.Shell; "
        "$lnk = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\\Handoff.lnk'); "
        "$lnk.TargetPath = '%TARGET%'; "
        "$lnk.WorkingDirectory = '%DIR%'; "
        "$lnk.IconLocation = '%TARGET%,0'; "
        "$lnk.Save()\"\r\n"
        "echo 已在桌面创建 Handoff 快捷方式（请勿单独拖出 Handoff.exe）。\r\n"
        "pause\r\n"
    )
    bat_path.write_text(content, encoding="utf-8")
    return bat_path


def sync_top_level_skills(bundle_dir: Path, skills_src: Path | None = None) -> Path | None:
    src = skills_src if skills_src is not None else (ROOT_DIR / "skills")
    if not src.exists():
        return None
    dst = bundle_dir / "skills"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    return dst


def find_iscc() -> Path | None:
    found = shutil.which("iscc") or shutil.which("ISCC")
    if found:
        return Path(found)
    for p in (
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ):
        if p.is_file():
            return p
    return None


def build_installer(version: str = "", iss_path: Path | None = None) -> Path:
    iscc = find_iscc()
    if iscc is None:
        raise FileNotFoundError("Inno Setup 6 (ISCC.exe) not found.")
    script = iss_path if iss_path is not None else ISS_FILE
    if not script.is_file():
        raise FileNotFoundError(f"Inno Setup script not found: {script}")
    if not version:
        from hub import __version__

        version = __version__
    res = subprocess.run([str(iscc), f"/DAppVersion={version}", str(script)], cwd=str(ROOT_DIR))
    if res.returncode != 0:
        raise RuntimeError(f"ISCC failed with exit code {res.returncode}")
    out_exe = DIST_DIR / f"{APP_NAME}-Setup-x64.exe"
    if not out_exe.is_file():
        raise FileNotFoundError(f"Expected installer not generated: {out_exe}")
    return out_exe


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Handoff Windows .exe bundle via PyInstaller")
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--zip", action="store_true")
    parser.add_argument("--zip-name", default=f"{APP_NAME}-windows-x64.zip")
    parser.add_argument("--installer", action="store_true")
    parser.add_argument("--direct", action="store_true")
    args = parser.parse_args(argv)

    if importlib.util.find_spec("PyInstaller") is None:
        print("Error: PyInstaller is not installed.", file=sys.stderr)
        return 1
    if args.clean:
        for folder in (BUILD_DIR, DIST_DIR):
            if folder.exists():
                shutil.rmtree(folder)

    res = subprocess.run(build_pyinstaller_command(use_spec=not args.direct, clean=args.clean), cwd=str(ROOT_DIR))
    if res.returncode != 0:
        return res.returncode

    bundle_dir = DIST_DIR / APP_NAME
    sync_top_level_skills(bundle_dir)
    write_portable_shortcut_helper(bundle_dir)
    exe_path = bundle_dir / (f"{APP_NAME}.exe" if sys.platform == "win32" else APP_NAME)
    mcp_path = bundle_dir / ("handoff-mcp.exe" if sys.platform == "win32" else "handoff-mcp")
    print(f"Build complete: {exe_path}")
    if mcp_path.exists():
        print(f"MCP companion:  {mcp_path}")
    if args.zip:
        zip_path = create_release_zip(bundle_dir, DIST_DIR / args.zip_name)
        print(f"Packaged zip: {zip_path} ({zip_path.stat().st_size / (1024 * 1024):.1f} MB)")
    if args.installer:
        print(f"Packaged installer: {build_installer()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
