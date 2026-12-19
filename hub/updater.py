"""In-app update checker and Windows in-place updater for Handoff.

Supports both:
- Inno Setup installer upgrades (`Handoff-Setup-x64.exe /SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS`)
- Portable bundle in-place updates (`Handoff-windows-x64.zip` swap that strictly preserves `data/`)
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any, Callable
import urllib.error
from urllib.parse import unquote, urlparse
import urllib.request
import zipfile

from hub import __version__
from hub.store import BASE_DIR

DEFAULT_GITHUB_REPO = "kyoron2/handoff-browser"
_ALLOWED_REDIRECT_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)
_SAFE_ASSET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ +-]{0,127}$")
_VERSION_RE = re.compile(r"(\d+)")
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0)
_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def parse_version(raw: str) -> tuple[int, ...]:
    """Parse a version tag like 'v1.2.3' or '1.2.0-rc1' into a comparable integer tuple."""
    text = (raw or "").strip().lstrip("vV")
    nums = [int(m) for m in _VERSION_RE.findall(text)]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest: str, current: str = __version__) -> bool:
    """Return True if `latest` is strictly newer than `current`."""
    lv = list(parse_version(latest))
    cv = list(parse_version(current))
    max_len = max(len(lv), len(cv))
    lv.extend([0] * (max_len - len(lv)))
    cv.extend([0] * (max_len - len(cv)))
    return tuple(lv) > tuple(cv)


def is_installer_install(base_dir: Path | None = None) -> bool:
    """Detect whether the current frozen app was installed via Inno Setup."""
    root = base_dir if base_dir is not None else BASE_DIR
    return (root / "unins000.exe").is_file()


def select_windows_asset(
    assets: list[dict[str, Any]],
    *,
    prefer_installer: bool = True,
) -> tuple[dict[str, Any] | None, str]:
    """Pick the best Windows update asset from a GitHub Release assets list.

    Returns (asset_dict_or_none, install_kind) where install_kind is 'installer', 'zip', or ''.
    """
    installer_asset: dict[str, Any] | None = None
    zip_asset: dict[str, Any] | None = None
    for item in assets or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        low = name.lower()
        url = str(item.get("browser_download_url") or "").strip()
        if not url:
            continue
        if low.endswith(".exe") and ("setup" in low or "installer" in low or "handoff" in low):
            if installer_asset is None or "setup" in low:
                installer_asset = item
        elif low.endswith(".zip") and ("windows" in low or "win" in low or "handoff" in low):
            if zip_asset is None or "windows" in low:
                zip_asset = item

    if prefer_installer:
        if installer_asset is not None:
            return installer_asset, "installer"
        if zip_asset is not None:
            return zip_asset, "zip"
    else:
        if zip_asset is not None:
            return zip_asset, "zip"
        if installer_asset is not None:
            return installer_asset, "installer"
    return None, ""


def validate_update_asset_url(
    url: str,
    *,
    repo: str = DEFAULT_GITHUB_REPO,
    allow_redirect_hosts: bool = False,
) -> str:
    """Strictly validate an update asset URL against the GitHub Releases HTTPS allowlist."""
    raw = (url or "").strip()
    if not raw or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError("更新下载地址无效或包含非法字符")
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise ValueError("仅允许使用 HTTPS 更新下载地址")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("更新下载地址不允许包含认证信息")
    if parsed.port not in (None, 443):
        raise ValueError("更新下载地址不允许使用非标准端口")

    host = (parsed.hostname or "").strip().lower()
    decoded_path = unquote(parsed.path or "")
    if "\x00" in decoded_path or "\\" in decoded_path:
        raise ValueError("更新下载地址路径包含非法字符")
    raw_segments = (parsed.path or "").split("/")
    decoded_segments = decoded_path.split("/")
    if ".." in raw_segments or ".." in decoded_segments:
        raise ValueError("更新下载地址路径不允许包含路径穿越片段")

    expected_prefix = f"/{repo.strip('/')}/releases/download/"
    if host == "github.com":
        if not decoded_path.lower().startswith(expected_prefix.lower()):
            raise ValueError(f"不允许的更新下载地址（仅允许 {repo} 的 GitHub Releases 链接）")
        rel = decoded_path[len(expected_prefix) :]
        parts = [p for p in rel.split("/") if p]
        if len(parts) < 2:
            raise ValueError("更新下载地址缺少 Release 标签或文件名")
        return raw

    if allow_redirect_hosts and host in _ALLOWED_REDIRECT_HOSTS:
        return raw

    raise ValueError(f"不允许的更新下载域名：{host or '(空)'}")


def sanitize_asset_name(name: str) -> str:
    """Validate and return a safe basename-only update asset filename."""
    raw = (name or "").strip()
    if not raw or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError("无效的更新包文件名")
    if "/" in raw or "\\" in raw or ".." in raw or ":" in raw:
        raise ValueError("更新包文件名不允许包含路径分隔符、盘符或 '..'")
    if raw in (".", ".."):
        raise ValueError("无效的更新包文件名")
    if PurePosixPath(raw).name != raw or PureWindowsPath(raw).name != raw:
        raise ValueError("更新包文件名必须为纯文件名")
    if not _SAFE_ASSET_NAME_RE.fullmatch(raw):
        raise ValueError("更新包文件名包含非法字符")
    return raw


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """Extract a zip archive into dest_dir while blocking Zip Slip path traversal and symlinks."""
    dest_root = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        for info in infos:
            member_name = info.filename
            if not member_name or "\x00" in member_name:
                raise ValueError("更新包包含无效条目名")
            # Reject Unix symlinks stored in zip archives
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError(f"更新包包含不支持的符号链接条目：{member_name}")
            if (
                member_name.startswith(("/", "\\"))
                or ":" in member_name
                or PurePosixPath(member_name).is_absolute()
                or PureWindowsPath(member_name).is_absolute()
            ):
                raise ValueError(f"更新包包含非法绝对路径（Zip Slip）：{member_name}")
            target = (dest_root / member_name).resolve()
            if not target.is_relative_to(dest_root):
                raise ValueError(f"更新包包含非法越界路径（Zip Slip）：{member_name}")
        for info in infos:
            zf.extract(info, dest_root)


class _SafeUpdateRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Restrict HTTP redirects during update downloads to GitHub Release asset hosts over HTTPS."""

    def __init__(self, repo: str = DEFAULT_GITHUB_REPO) -> None:
        super().__init__()
        self._repo = repo

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        validate_update_asset_url(newurl, repo=self._repo, allow_redirect_hosts=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_opener(proxy_url: str = "", *, restrict_update_redirects: bool = False) -> urllib.request.OpenerDirector:
    handlers: list[Any] = []
    if restrict_update_redirects:
        handlers.append(_SafeUpdateRedirectHandler())
    cleaned = (proxy_url or "").strip()
    if cleaned and cleaned.lower() != "direct":
        handlers.append(urllib.request.ProxyHandler({"http": cleaned, "https": cleaned}))
    return urllib.request.build_opener(*handlers)


def _open_url_with_fallback(
    req: urllib.request.Request,
    *,
    proxy_url: str = "",
    timeout: float = 15.0,
    restrict_update_redirects: bool = False,
) -> Any:
    """Try system/direct first, then fall back to configured proxy (or vice versa)."""
    candidates = [proxy_url, ""] if (proxy_url and proxy_url.lower() != "direct") else [""]
    last_exc: Exception | None = None
    for p in candidates:
        try:
            opener = _build_opener(p, restrict_update_redirects=restrict_update_redirects)
            return opener.open(req, timeout=timeout)
        except Exception as exc:
            last_exc = exc
    assert last_exc is not None
    raise last_exc


def check_for_updates(
    *,
    current_version: str = __version__,
    repo: str = DEFAULT_GITHUB_REPO,
    proxy_url: str = "",
    base_dir: Path | None = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Query GitHub Releases API for the latest release and compare with current_version."""
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"Handoff/{current_version}",
        },
    )
    try:
        with _open_url_with_fallback(req, proxy_url=proxy_url, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {
                "ok": True,
                "current_version": current_version,
                "latest_version": current_version,
                "has_update": False,
                "release_url": f"https://github.com/{repo}/releases",
                "release_notes": "",
                "asset_name": "",
                "asset_url": "",
                "asset_size": 0,
                "install_kind": "",
                "message": "仓库尚未发布任何 Release 版本",
            }
        raise RuntimeError(f"检查更新失败（HTTP {exc.code}）") from exc
    except Exception as exc:
        raise RuntimeError(f"无法连接 GitHub 检查更新：{exc}") from exc

    tag_name = str(payload.get("tag_name") or "").strip()
    latest_ver = tag_name.lstrip("vV") or current_version
    release_url = str(payload.get("html_url") or f"https://github.com/{repo}/releases")
    release_notes = str(payload.get("body") or "").strip()
    published_at = str(payload.get("published_at") or "")
    assets = payload.get("assets") or []

    prefer_inst = is_installer_install(base_dir)
    asset, install_kind = select_windows_asset(assets, prefer_installer=prefer_inst)
    has_upd = is_newer_version(latest_ver, current_version)

    return {
        "ok": True,
        "current_version": current_version,
        "latest_version": latest_ver,
        "tag_name": tag_name,
        "has_update": has_upd,
        "release_url": release_url,
        "release_notes": release_notes[:2000],
        "published_at": published_at,
        "asset_name": str(asset.get("name") or "") if asset else "",
        "asset_url": str(asset.get("browser_download_url") or "") if asset else "",
        "asset_size": int(asset.get("size") or 0) if asset else 0,
        "install_kind": install_kind,
        "frozen": bool(getattr(sys, "frozen", False)),
    }


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def build_zip_update_ps_script(
    *,
    current_pid: int,
    stage_dir: Path,
    target_dir: Path,
    relaunch_exe: Path,
) -> str:
    """Generate a PowerShell script that swaps frozen bundle files in-place without touching `data/`."""
    return "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            f"$targetPid = {int(current_pid)}",
            f"$stageDir = {_ps_quote(str(stage_dir.resolve()))}",
            f"$targetDir = {_ps_quote(str(target_dir.resolve()))}",
            f"$relaunchExe = {_ps_quote(str(relaunch_exe.resolve()))}",
            "# Wait for running Handoff.exe to exit cleanly (max 25s)",
            "for ($i = 0; $i -lt 50; $i++) {",
            "  if (-not (Get-Process -Id $targetPid -ErrorAction SilentlyContinue)) { break }",
            "  Start-Sleep -Milliseconds 500",
            "}",
            "Start-Sleep -Milliseconds 400",
            "# Replace bundle items while strictly preserving data/ and portable.flag",
            "$items = Get-ChildItem -Path $stageDir -Force",
            "foreach ($item in $items) {",
            "  if ($item.Name -ieq 'data' -or $item.Name -ieq 'portable.flag') { continue }",
            "  $dest = Join-Path $targetDir $item.Name",
            "  if (Test-Path $dest) { Remove-Item -Path $dest -Recurse -Force -ErrorAction SilentlyContinue }",
            "  Copy-Item -Path $item.FullName -Destination $dest -Recurse -Force",
            "}",
            "if (Test-Path $relaunchExe) {",
            "  Start-Process -FilePath $relaunchExe -WorkingDirectory $targetDir",
            "}",
            "Remove-Item -Path $stageDir -Recurse -Force -ErrorAction SilentlyContinue",
        ]
    )


def _locate_extracted_bundle_root(extract_dir: Path) -> Path:
    """Locate the folder inside an extracted zip that directly contains Handoff.exe."""
    if (extract_dir / "Handoff.exe").is_file():
        return extract_dir
    for child in extract_dir.iterdir():
        if child.is_dir() and (child / "Handoff.exe").is_file():
            return child
    raise RuntimeError("下载的更新包中未找到 Handoff.exe，已中止更新")


class UpdateManager:
    """Coordinates checking, downloading, and applying in-place updates safely."""

    def __init__(self, on_quit: Callable[[], None] | None = None) -> None:
        self._lock = threading.RLock()
        self._on_quit = on_quit
        self._status: dict[str, Any] = {
            "state": "idle",  # idle | downloading | applying | error
            "progress": 0,
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "message": "",
            "latest_version": "",
            "asset_name": "",
            "install_kind": "",
        }
        self._last_check: dict[str, Any] | None = None

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def check(self, *, proxy_url: str = "", repo: str = DEFAULT_GITHUB_REPO) -> dict[str, Any]:
        info = check_for_updates(proxy_url=proxy_url, repo=repo)
        with self._lock:
            self._last_check = dict(info)
            if self._status["state"] not in ("downloading", "applying"):
                self._status["latest_version"] = info.get("latest_version", "")
                self._status["asset_name"] = info.get("asset_name", "")
                self._status["install_kind"] = info.get("install_kind", "")
        return info

    def start_apply(
        self,
        *,
        asset_url: str = "",
        asset_name: str = "",
        install_kind: str = "",
        proxy_url: str = "",
    ) -> dict[str, Any]:
        if sys.platform != "win32":
            raise RuntimeError("应用内一键原地更新目前仅支持 Windows")
        if not getattr(sys, "frozen", False):
            raise RuntimeError("当前为源码运行模式，请直接在仓库目录执行 git pull 更新")

        with self._lock:
            if self._status["state"] in ("downloading", "applying"):
                return dict(self._status)
            cached = self._last_check or {}
            url = (asset_url or str(cached.get("asset_url") or "")).strip()
            name = (asset_name or str(cached.get("asset_name") or "")).strip()
            kind = (install_kind or str(cached.get("install_kind") or "")).strip()
            if not url or not name:
                raise ValueError("缺少更新包下载地址，请先点击「检查更新」")
            url = validate_update_asset_url(url)
            name = sanitize_asset_name(name)
            if not kind:
                kind = "installer" if name.lower().endswith(".exe") else "zip"
            self._status.update(
                {
                    "state": "downloading",
                    "progress": 0,
                    "downloaded_bytes": 0,
                    "total_bytes": int(cached.get("asset_size") or 0),
                    "message": f"正在下载 {name}...",
                    "asset_name": name,
                    "install_kind": kind,
                }
            )

        threading.Thread(
            target=self._download_and_apply_worker,
            args=(url, name, kind, proxy_url),
            daemon=True,
        ).start()
        return self.get_status()

    def _download_and_apply_worker(
        self,
        url: str,
        name: str,
        kind: str,
        proxy_url: str,
    ) -> None:
        try:
            url = validate_update_asset_url(url)
            name = sanitize_asset_name(name)
            work_dir = (Path(tempfile.gettempdir()) / "handoff_update").resolve()
            work_dir.mkdir(parents=True, exist_ok=True)
            download_path = (work_dir / name).resolve()
            if not download_path.is_relative_to(work_dir):
                raise ValueError("更新包保存路径非法")
            tmp_path = download_path.with_suffix(download_path.suffix + ".part")

            req = urllib.request.Request(url, headers={"User-Agent": f"Handoff/{__version__}"})
            with _open_url_with_fallback(
                req,
                proxy_url=proxy_url,
                timeout=60.0,
                restrict_update_redirects=True,
            ) as resp:
                total = int(resp.headers.get("Content-Length") or "0")
                downloaded = 0
                with tmp_path.open("wb") as fp:
                    while True:
                        chunk = resp.read(128 * 1024)
                        if not chunk:
                            break
                        fp.write(chunk)
                        downloaded += len(chunk)
                        pct = int(min(99, downloaded * 100 / total)) if total > 0 else 50
                        with self._lock:
                            self._status["downloaded_bytes"] = downloaded
                            if total > 0:
                                self._status["total_bytes"] = total
                            self._status["progress"] = pct

            os.replace(tmp_path, download_path)

            with self._lock:
                self._status["state"] = "applying"
                self._status["progress"] = 100
                self._status["message"] = "下载完成，正在原地更新并重启 Handoff..."

            if kind == "installer":
                subprocess.Popen(
                    [
                        str(download_path),
                        "/SILENT",
                        "/CLOSEAPPLICATIONS",
                        "/RESTARTAPPLICATIONS",
                    ],
                    creationflags=_DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP,
                    close_fds=True,
                )
            else:
                stage_parent = work_dir / "stage"
                if stage_parent.exists():
                    shutil.rmtree(stage_parent, ignore_errors=True)
                stage_parent.mkdir(parents=True, exist_ok=True)
                safe_extract_zip(download_path, stage_parent)
                bundle_root = _locate_extracted_bundle_root(stage_parent)
                ps_script = build_zip_update_ps_script(
                    current_pid=os.getpid(),
                    stage_dir=bundle_root,
                    target_dir=BASE_DIR,
                    relaunch_exe=Path(sys.executable).resolve(),
                )
                script_file = work_dir / "apply_update.ps1"
                script_file.write_text(ps_script, encoding="utf-8")
                subprocess.Popen(
                    [
                        "powershell",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(script_file),
                    ],
                    creationflags=_CREATE_NO_WINDOW | _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP,
                    close_fds=True,
                )

            if callable(self._on_quit):
                # Give HTTP response a moment to reach the UI before shutting down
                threading.Timer(0.6, self._on_quit).start()
        except Exception as exc:
            with self._lock:
                self._status["state"] = "error"
                self._status["message"] = f"更新失败：{exc}"
