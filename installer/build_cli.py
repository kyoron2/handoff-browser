"""Cross-platform standalone CLI PyInstaller build helper (--onedir, zero GUI deps)."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

INSTALLER_DIR = Path(__file__).resolve().parent
ROOT_DIR = INSTALLER_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

SPEC_FILE = INSTALLER_DIR / "HandoffCLI.spec"
DIST_DIR = ROOT_DIR / "dist"
BUILD_DIR = ROOT_DIR / "build"
BUNDLE_NAME = "handoff-cli"


def detect_target_triple(system_name: str | None = None, machine_name: str | None = None) -> str:
    """将当前操作系统与 CPU 架构规范化为发布产物标识（如 windows-x64 / macos-arm64 / linux-x64）。"""
    sys_low = (system_name or platform.system()).strip().lower()
    if sys_low.startswith("win"):
        os_tag = "windows"
    elif sys_low == "darwin":
        os_tag = "macos"
    else:
        os_tag = "linux"

    mach_low = (machine_name or platform.machine()).strip().lower()
    if mach_low in ("amd64", "x86_64", "x64"):
        arch_tag = "x64"
    elif mach_low in ("arm64", "aarch64"):
        arch_tag = "arm64"
    else:
        arch_tag = mach_low or "unknown"
    return f"{os_tag}-{arch_tag}"


def default_archive_name(target: str) -> str:
    """Windows 使用 .zip，macOS / Linux 使用 .tar.gz（保留可执行权限位）。"""
    ext = "zip" if target.startswith("windows-") else "tar.gz"
    return f"{BUNDLE_NAME}-{target}.{ext}"


def build_pyinstaller_command(*, clean: bool = False) -> list[str]:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm"]
    if clean:
        cmd.append("--clean")
    cmd.append(str(SPEC_FILE))
    return cmd


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_sha256_file(archive_path: Path) -> Path:
    digest = compute_sha256(archive_path)
    sha_path = archive_path.with_name(archive_path.name + ".sha256")
    sha_path.write_text(f"{digest}  {archive_path.name}\n", encoding="utf-8")
    return sha_path


def create_cli_archive(bundle_dir: Path, archive_path: Path) -> Path:
    """将 --onedir 产物打成发布压缩包（顶层保留 handoff.exe / handoff 与 _internal/）。"""
    if not bundle_dir.is_dir():
        raise FileNotFoundError(f"CLI bundle directory not found: {bundle_dir}")
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    if archive_path.name.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file_path in sorted(bundle_dir.rglob("*")):
                if file_path.is_file():
                    zf.write(file_path, file_path.relative_to(bundle_dir))
    elif archive_path.name.endswith(".tar.gz"):
        with tarfile.open(archive_path, "w:gz") as tf:
            for file_path in sorted(bundle_dir.rglob("*")):
                rel = file_path.relative_to(bundle_dir)
                tf.add(file_path, arcname=rel.as_posix(), recursive=False)
    else:
        raise ValueError(f"Unsupported archive format: {archive_path.name}")
    return archive_path


def run_smoke_test(exe_path: Path) -> None:
    """脱离仓库与虚拟环境验证打包后的独立 CLI 二进制核心命令。"""
    if not exe_path.is_file():
        raise FileNotFoundError(f"CLI executable not found: {exe_path}")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        data_dir = tmp_path / "data"
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("VIRTUAL_ENV", None)

        # 1) --version
        r_ver = subprocess.run(
            [str(exe_path), "--version", "--json"],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if r_ver.returncode != 0:
            raise RuntimeError(f"CLI --version failed ({r_ver.returncode}): {r_ver.stderr}")
        ver_data = json.loads(r_ver.stdout)
        if not ver_data.get("ok") or not ver_data.get("version"):
            raise RuntimeError(f"Unexpected --version output: {r_ver.stdout}")

        # 2) doctor --data-dir <tmp>
        r_doc = subprocess.run(
            [str(exe_path), "--data-dir", str(data_dir), "doctor", "--json"],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if r_doc.returncode != 0:
            raise RuntimeError(f"CLI doctor failed ({r_doc.returncode}): {r_doc.stderr}")
        doc_data = json.loads(r_doc.stdout)
        if not doc_data.get("ok"):
            raise RuntimeError(f"Unexpected doctor output: {r_doc.stdout}")

        # 3) install-mcp --print 必须指向自身 + ["mcp"]
        r_mcp = subprocess.run(
            [str(exe_path), "install-mcp", "--print", "--json"],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if r_mcp.returncode != 0:
            raise RuntimeError(f"CLI install-mcp --print failed ({r_mcp.returncode}): {r_mcp.stderr}")
        mcp_data = json.loads(r_mcp.stdout)
        if Path(mcp_data.get("command", "")).resolve() != exe_path.resolve() or mcp_data.get("args") != ["mcp"]:
            raise RuntimeError(f"Unexpected frozen CLI MCP spec: {mcp_data}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone self-contained Handoff CLI via PyInstaller")
    parser.add_argument("--clean", action="store_true", help="Clean CLI build/dist artifacts before building")
    parser.add_argument("--archive", action="store_true", help="Package --onedir output as .zip / .tar.gz + .sha256")
    parser.add_argument("--target", default="", help="Override target triple (e.g. windows-x64, macos-arm64, linux-x64)")
    parser.add_argument("--archive-name", default="", help="Override output archive filename inside dist/")
    parser.add_argument("--smoke-test", action="store_true", help="Run out-of-tree smoke tests on the built binary")
    args = parser.parse_args(argv)

    if importlib.util.find_spec("PyInstaller") is None:
        print("Error: PyInstaller is not installed.", file=sys.stderr)
        return 1

    bundle_dir = DIST_DIR / BUNDLE_NAME
    cli_build_dir = BUILD_DIR / "HandoffCLI"
    if args.clean:
        for folder in (cli_build_dir, bundle_dir):
            if folder.exists():
                shutil.rmtree(folder)

    res = subprocess.run(build_pyinstaller_command(clean=args.clean), cwd=str(ROOT_DIR))
    if res.returncode != 0:
        return res.returncode

    exe_name = "handoff.exe" if sys.platform == "win32" else "handoff"
    exe_path = bundle_dir / exe_name
    if not exe_path.is_file():
        print(f"Error: expected CLI binary not found: {exe_path}", file=sys.stderr)
        return 1
    print(f"Build complete: {exe_path}")

    if args.smoke_test:
        run_smoke_test(exe_path)
        print("Smoke test passed.")

    if args.archive:
        target = args.target.strip() or detect_target_triple()
        archive_name = args.archive_name.strip() or default_archive_name(target)
        archive_path = create_cli_archive(bundle_dir, DIST_DIR / archive_name)
        sha_path = write_sha256_file(archive_path)
        size_mb = archive_path.stat().st_size / (1024 * 1024)
        print(f"Packaged CLI archive: {archive_path} ({size_mb:.1f} MB)")
        print(f"SHA256 checksum:      {sha_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
