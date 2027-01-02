"""GitHub Release 自更新检测与安全下载器（基于 httpx）。"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from hub import __version__
from hub.core.config import BASE_DIR

GITHUB_REPO = "kyoron2/handoff-browser"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
ALLOWED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)


def parse_version(raw: str) -> tuple[int, ...]:
    cleaned = re.sub(r"^[vV]", "", (raw or "").strip())
    parts = re.findall(r"\d+", cleaned.split("-", 1)[0])
    return tuple(int(p) for p in parts[:4]) if parts else (0,)


def is_newer_version(latest: str, current: str = __version__) -> bool:
    return parse_version(latest) > parse_version(current)


def is_installer_install(base_dir: Path | None = None) -> bool:
    root = base_dir if base_dir is not None else BASE_DIR
    return (root / "unins000.exe").is_file()


def select_windows_asset(assets: list[dict[str, Any]], *, prefer_installer: bool = False) -> dict[str, Any] | None:
    if not isinstance(assets, list):
        return None
    installer, portable = None, None
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").lower()
        if "setup" in name and name.endswith(".exe"):
            installer = item
        elif "windows" in name and name.endswith(".zip"):
            portable = item
    return (installer or portable) if prefer_installer else (portable or installer)


def validate_update_asset_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_DOWNLOAD_HOSTS:
        raise ValueError(f"拒绝不信任的更新下载地址：{url}")
    return url


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = (dest_resolved / member.filename).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(f"更新包包含非法路径：{member.filename}")
            zf.extract(member, dest_resolved)


def check_for_updates(proxy_url: str = "", timeout: float = 8.0) -> dict[str, Any]:
    """查询 GitHub Release 最新版本并对比当前运行版本。"""
    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "headers": {"Accept": "application/vnd.github+json", "User-Agent": f"Handoff/{__version__}"},
    }
    if proxy_url and proxy_url.lower() != "direct":
        kwargs["proxy"] = proxy_url
    try:
        with httpx.Client(**kwargs) as client:
            resp = client.get(LATEST_RELEASE_API)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as exc:
        err_msg = f"检查更新失败：{exc}"
        return {
            "ok": False,
            "current_version": __version__,
            "has_update": False,
            "error": err_msg,
            "message": err_msg,
            "asset_url": "",
            "asset_name": "",
            "asset_size": 0,
            "install_kind": "installer" if is_installer_install() else "portable",
        }

    tag = str(data.get("tag_name") or "").strip()
    latest = tag.lstrip("vV")
    prefer_inst = is_installer_install()
    asset = select_windows_asset(data.get("assets") or [], prefer_installer=prefer_inst)
    has_upd = is_newer_version(latest, __version__)
    install_kind = "installer" if prefer_inst else "portable"
    asset_url = str((asset or {}).get("browser_download_url") or "")
    asset_name = str((asset or {}).get("name") or "")
    asset_size = int((asset or {}).get("size") or 0)
    return {
        "ok": True,
        "current_version": __version__,
        "latest_version": latest,
        "has_update": has_upd,
        "release_url": str(data.get("html_url") or ""),
        "notes": str(data.get("body") or "")[:2000],
        "asset": asset,
        "asset_url": asset_url,
        "asset_name": asset_name,
        "asset_size": asset_size,
        "install_mode": install_kind,
        "install_kind": install_kind,
        "message": (
            f"发现新版本 v{latest}（当前 v{__version__}）"
            if has_upd
            else f"当前已是最新版本（v{__version__}）"
        ),
    }


class UpdateManager:
    """管理异步下载与 Windows 热替换更新流程。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._status: dict[str, Any] = {"state": "idle", "progress": 0, "message": "", "error": ""}

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def _set_status(self, **kwargs: Any) -> None:
        with self._lock:
            self._status.update(kwargs)

    def start_apply(self, asset: dict[str, Any], *, proxy_url: str = "") -> dict[str, Any]:
        dl_url_preview = str(
            (asset or {}).get("browser_download_url") or (asset or {}).get("asset_url") or ""
        ).strip()
        validate_update_asset_url(dl_url_preview)
        asset_name = str((asset or {}).get("name") or (asset or {}).get("asset_name") or "handoff-update.zip").strip()

        with self._lock:
            if self._status.get("state") in ("downloading", "extracting", "ready"):
                return dict(self._status)
            self._status = {"state": "downloading", "progress": 5, "message": "正在下载更新包…", "error": ""}

        def _worker() -> None:
            try:
                dl_url = validate_update_asset_url(dl_url_preview)
                name = Path(asset_name or "handoff-update.zip").name
                tmp_dir = Path(tempfile.mkdtemp(prefix="handoff_update_"))
                dest_file = tmp_dir / name
                kwargs: dict[str, Any] = {"timeout": 120.0, "follow_redirects": True}
                if proxy_url and proxy_url.lower() != "direct":
                    kwargs["proxy"] = proxy_url
                with httpx.Client(**kwargs) as client:
                    with client.stream("GET", dl_url) as resp:
                        resp.raise_for_status()
                        total = int(resp.headers.get("content-length") or 0)
                        done = 0
                        with dest_file.open("wb") as fh:
                            for chunk in resp.iter_bytes(65536):
                                fh.write(chunk)
                                done += len(chunk)
                                if total > 0:
                                    self._set_status(progress=min(90, int(done * 90 / total)))
                self._set_status(state="ready", progress=100, message=f"已下载至 {dest_file}", file_path=str(dest_file))
                if os.name == "nt" and dest_file.suffix.lower() == ".exe":
                    subprocess.Popen([str(dest_file)], close_fds=True)
            except Exception as exc:
                self._set_status(state="error", progress=0, error=str(exc), message=f"更新失败：{exc}")

        threading.Thread(target=_worker, daemon=True).start()
        return self.get_status()
