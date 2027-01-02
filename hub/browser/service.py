"""浏览器窗口业务编排服务：启停、localhost IPC 委托、健康巡检与人工接力登录。

重要架构修正：
- 保留轻量化 localhost IPC 委托：若同 data_dir 的桌面端 ``Handoff.exe`` 正在运行，
  MCP 等外部进程优先委托桌面端拉起浏览器，避免 Windows Job Object 在 MCP 退出时连坐杀浏览器。
"""

from __future__ import annotations

import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

from hub.accounts.service import AccountService
from hub.browser.driver import (
    BrowserDriver,
    cdp_list_tabs,
    cdp_open_new_tab,
    validate_browser_url,
)
from hub.browser.proxy import redact_proxy_url
from hub.core.database import Database
from hub.core.errors import NotFoundError, ValidationError

_TOKEN_META_RE = re.compile(r'<meta\s+name="handoff-token"\s+content="([^"]+)"', re.IGNORECASE)


def _same_dir(a: str | Path, b: str | Path) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except OSError:
        return False


class BrowserService:
    """统一编排独立窗口生命周期、纯净登录与跨进程委托。"""

    def __init__(self, db: Database, accounts: AccountService, driver: BrowserDriver | None = None) -> None:
        self.db = db
        self.accounts = accounts
        self.driver = driver if driver is not None else BrowserDriver()

    @property
    def profiles_dir(self) -> Path:
        return self.db.profiles_dir

    def running_ids(self) -> list[str]:
        return self.driver.running_ids(self.profiles_dir)

    def running_cdp_ports(self, *, force: bool = False) -> dict[str, int]:
        return self.driver.running_cdp_ports(self.profiles_dir, force=force)

    def get_cdp_info(self, account_id: str, *, force: bool = False) -> dict[str, Any] | None:
        return self.driver.get_cdp_info(self.profiles_dir, account_id, force=force)

    def get_window_state(self, account_id: str, *, force: bool = False) -> dict[str, Any]:
        return self.driver.get_window_state(self.profiles_dir, account_id, force=force)

    def _try_delegate_launch_to_desktop(
        self,
        account_id: str,
        *,
        mode: str = "normal",
        url: str | None = None,
        enable_cdp: bool = False,
        minimize: bool | None = None,
        restart_if_no_cdp: bool = False,
        allow_direct_fallback: bool = False,
        port: int = 18420,
    ) -> dict[str, Any] | None:
        """若本机桌面端分享同一 data_dir，委托其托管浏览器进程以规避 Job Object 连坐。"""
        if os.environ.get("HANDOFF_INSIDE_DESKTOP") == "1":
            return None
        target_port = int(os.environ.get("HANDOFF_PORT") or port or 18420)
        base = f"http://127.0.0.1:{target_port}"
        try:
            with httpx.Client(trust_env=False, timeout=0.6) as client:
                health_resp = client.get(f"{base}/api/health")
                if health_resp.status_code != 200:
                    return None
                health = health_resp.json()
                if not isinstance(health, dict) or health.get("app") != "handoff":
                    return None
                daemon_dir = health.get("data_dir")
                if not daemon_dir or not _same_dir(str(daemon_dir), self.db.data_dir):
                    return None
                html_resp = client.get(f"{base}/", timeout=1.5)
                m = _TOKEN_META_RE.search(html_resp.text)
                if not m:
                    return None
                payload: dict[str, Any] = {
                    "mode": mode,
                    "enable_cdp": bool(enable_cdp),
                    "restart_for_cdp": bool(restart_if_no_cdp),
                    "allow_direct_fallback": bool(allow_direct_fallback),
                }
                if url:
                    payload["url"] = url
                if minimize is not None:
                    payload["minimize"] = bool(minimize)
                    if not minimize:
                        payload["show"] = True
                res = client.post(
                    f"{base}/api/accounts/{account_id}/launch",
                    json=payload,
                    headers={"X-Handoff-Token": m.group(1)},
                    timeout=15.0,
                )
                if res.status_code == 200:
                    data = res.json()
                    if isinstance(data, dict):
                        data.setdefault("delegated", True)
                        return data
        except (httpx.HTTPError, ValueError):
            return None
        return None

    def launch(
        self,
        account_id: str,
        *,
        mode: str = "normal",
        target_url: str | None = None,
        enable_cdp: bool = False,
        minimize: bool | None = None,
        allow_delegate: bool = True,
        restart_if_no_cdp: bool = False,
        allow_direct_fallback: bool = False,
    ) -> dict[str, Any]:
        acc = self.accounts.get_account_internal(account_id)
        if acc is None:
            raise NotFoundError("账号不存在")
        if allow_delegate:
            delegated = self._try_delegate_launch_to_desktop(
                acc["id"],
                mode=mode,
                url=target_url,
                enable_cdp=enable_cdp,
                minimize=minimize,
                restart_if_no_cdp=restart_if_no_cdp,
                allow_direct_fallback=allow_direct_fallback,
            )
            if delegated is not None:
                return delegated
        effective_proxy = self.accounts.resolve_proxy_for_account(acc["id"])
        raw_setting = (acc.get("_raw_proxy_url") or "").strip()
        if raw_setting.lower() == "direct" or effective_proxy.strip().lower() == "direct":
            effective_proxy = ""
            raw_setting = "direct"
        res = self.driver.launch_window(
            profiles_dir=self.profiles_dir,
            account=acc,
            effective_proxy=effective_proxy,
            raw_proxy_setting=raw_setting,
            mode=mode,
            target_url=target_url,
            enable_cdp=enable_cdp,
            minimize=minimize,
            restart_if_no_cdp=restart_if_no_cdp,
            allow_direct_fallback=allow_direct_fallback,
        )
        self.accounts.touch_launched(acc["id"], mode="cdp" if enable_cdp else mode)
        return res

    def stop(self, account_id: str) -> dict[str, Any]:
        return self.driver.stop(self.profiles_dir, account_id)

    def list_tabs(self, account_id: str) -> list[dict[str, Any]]:
        info = self.get_cdp_info(account_id, force=True)
        if not info or not info.get("ready"):
            raise ValidationError("该窗口未开启 CDP 调试端口，请先启动窗口")
        tabs = cdp_list_tabs(int(info["cdp_port"]), timeout=3.0)
        return [
            {"id": str(t.get("id") or ""), "title": str(t.get("title") or ""), "url": str(t.get("url") or "")}
            for t in tabs
        ]

    def open_url(self, account_id: str, url: str) -> dict[str, Any]:
        clean = validate_browser_url(url)
        info = self.get_cdp_info(account_id, force=True)
        if not info or not info.get("ready"):
            res = self.launch(account_id, target_url=clean, enable_cdp=True)
            return {"ok": True, "url": clean, "launched": True, "cdp_http": res.get("cdp_http", "")}
        cdp_open_new_tab(int(info["cdp_port"]), clean)
        return {"ok": True, "url": clean, "launched": False, "cdp_http": info["cdp_http"]}

    def launch_multiple(
        self,
        account_ids: list[str],
        *,
        mode: str = "normal",
        enable_cdp: bool = False,
    ) -> dict[str, Any]:
        results = []
        launched_ids: list[str] = []
        reused_ids: list[str] = []
        failed_ids: list[str] = []
        for aid in list(dict.fromkeys(account_ids)):
            try:
                res = self.launch(aid, mode=mode, enable_cdp=enable_cdp)
                is_reused = bool(res.get("reused"))
                if is_reused:
                    reused_ids.append(aid)
                else:
                    launched_ids.append(aid)
                results.append({"account_id": aid, "ok": True, "reused": is_reused, "already_running": is_reused})
            except Exception as exc:
                failed_ids.append(aid)
                results.append({"account_id": aid, "ok": False, "error": redact_proxy_url(str(exc))})
        return {
            "ok": True,
            "results": results,
            "launched": sum(1 for r in results if r["ok"]),
            "launched_ids": launched_ids,
            "reused_ids": reused_ids,
            "already_running_ids": reused_ids,
            "failed_ids": failed_ids,
        }

    def stop_multiple(self, account_ids: list[str]) -> dict[str, Any]:
        results = []
        stopped_ids: list[str] = []
        already_stopped_ids: list[str] = []
        for aid in list(dict.fromkeys(account_ids)):
            res = self.stop(aid)
            is_stopped = bool(res.get("stopped"))
            if is_stopped:
                stopped_ids.append(aid)
            else:
                already_stopped_ids.append(aid)
            results.append({"account_id": aid, "ok": True, "stopped": is_stopped})
        return {
            "ok": True,
            "results": results,
            "stopped": len(stopped_ids),
            "stopped_ids": stopped_ids,
            "already_stopped_ids": already_stopped_ids,
        }

    def batch_clear_cache(self, account_ids: list[str]) -> dict[str, Any]:
        results = []
        total_mb = 0.0
        for aid in list(dict.fromkeys(account_ids)):
            try:
                res = self.driver.clear_profile_cache(self.profiles_dir, aid)
                total_mb += float(res.get("freed_mb") or 0.0)
                results.append(res)
            except Exception as exc:
                results.append({"ok": False, "account_id": aid, "error": str(exc)})
        cleaned = sum(1 for r in results if r.get("ok"))
        return {"ok": True, "cleaned": cleaned, "freed_mb": round(total_mb, 2), "results": results}

    def check_health(self, account_id: str, *, timeout: float = 4.0) -> dict[str, Any]:
        res = self.driver.check_login_health(self.profiles_dir, account_id, timeout=timeout)
        return {"account_id": account_id, "url": str(res.get("matched_url") or ""), **res}

    def batch_check_health(self, account_ids: list[str], *, max_workers: int = 3, timeout: float = 4.0) -> list[dict[str, Any]]:
        clean = list(dict.fromkeys(str(i).strip() for i in account_ids if str(i).strip()))
        if not clean:
            return []
        workers = max(1, min(3, max_workers, len(clean)))

        def _one(aid: str) -> dict[str, Any]:
            try:
                res = self.driver.check_login_health(self.profiles_dir, aid, timeout=timeout)
            except Exception:
                res = {"status": "unknown", "reason": "健康检测异常", "tabs_checked": 0, "matched_url": "", "matched_title": ""}
            return {"account_id": aid, "url": str(res.get("matched_url") or ""), **res}

        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(_one, clean))

    # ── 纯净登录与人工接力（桌面端 + MCP 共用） ──────────────────────────────

    def start_official_login(
        self,
        *,
        profile_id: str | None = None,
        browser: str = "edge",
        proxy_url: str = "",
        start_url: str = "",
    ) -> dict[str, Any]:
        pid = profile_id or uuid.uuid4().hex[:12]
        raw_proxy = (proxy_url or "").strip()
        eff_proxy = "" if raw_proxy.lower() == "direct" else raw_proxy
        return self.driver.start_clean_login(
            profiles_dir=self.profiles_dir,
            profile_id=pid,
            browser=browser or "edge",
            effective_proxy=eff_proxy,
            raw_proxy_setting=raw_proxy,
            start_url=start_url,
        )

    def poll_official_login(self, profile_id: str) -> dict[str, Any]:
        return self.driver.detect_signed_in_account(self.profiles_dir, profile_id)

    def cancel_official_login(self, profile_id: str) -> dict[str, Any]:
        self.driver.delete_profile_dir(self.profiles_dir, profile_id)
        return {"ok": True, "profile_id": profile_id}

    def profile_size_mb(self, account_id: str) -> float:
        return self.driver.profile_size_mb(self.profiles_dir, account_id)

    def delete_profile_dir(self, account_id: str) -> None:
        self.driver.delete_profile_dir(self.profiles_dir, account_id)

    def clear_profile_cache(self, account_id: str) -> dict[str, Any]:
        return self.driver.clear_profile_cache(self.profiles_dir, account_id)
