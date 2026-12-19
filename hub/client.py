"""Zero-dependency Python SDK for connecting to local Handoff isolated browser windows.

Strictly communicates with loopback HTTP endpoints (127.0.0.1 / localhost / ::1)
and never extracts cookies or secrets.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urlparse

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _validate_loopback_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip().rstrip("/")
    if not cleaned:
        return "http://127.0.0.1:18420"
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"HandoffClient base_url 仅支持 http/https 协议：{cleaned}")
    host = (parsed.hostname or "").strip().lower()
    if host not in _LOOPBACK_HOSTS:
        raise ValueError(f"出于安全限制，HandoffClient 仅允许连接本机 loopback 地址（拒绝 {host or cleaned}）")
    if parsed.username or parsed.password:
        raise ValueError("HandoffClient base_url 不允许携带内嵌凭据")
    return cleaned


def _probe_cdp_ws(cdp_http: str, timeout: float = 3.0) -> str:
    if not cdp_http:
        return ""
    url = cdp_http.rstrip("/") + "/json/version"
    try:
        req = urllib.request.Request(url, method="GET")
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if isinstance(data, dict):
                return str(data.get("webSocketDebuggerUrl") or "").strip()
    except Exception:
        return ""
    return ""


@dataclass
class HandoffSession:
    """Handle to a running isolated browser window with localhost CDP endpoints."""

    account_id: str
    label: str
    email: str
    browser: str
    cdp_port: int
    cdp_http: str
    cdp_ws: str = ""
    ai_readonly: bool = False
    ai_paused: bool = False
    ai_allowed_domains: str = ""
    reused: bool = False
    auto_close: bool = False
    _client: HandoffClient | None = field(default=None, repr=False, compare=False)

    def close(self) -> dict[str, Any]:
        """Stop this isolated browser window via the parent HandoffClient."""
        if self._client is None:
            return {"ok": False, "error": "detached session"}
        return self._client.disconnect(self.account_id)

    def __enter__(self) -> HandoffSession:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self.auto_close and self._client is not None:
            try:
                self.close()
            except Exception:
                pass


class HandoffClient:
    """Minimal zero-dependency Python client for local Handoff (`handoff-browser`)."""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        resolved = base_url if base_url is not None else os.environ.get("HANDOFF_BASE_URL", "http://127.0.0.1:18420")
        self.base_url = _validate_loopback_url(resolved)
        self.token = (token if token is not None else os.environ.get("HANDOFF_API_TOKEN", "")).strip()
        self.timeout = max(1.0, float(timeout or 15.0))

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers: dict[str, str] = {"Accept": "application/json"}
        if self.token:
            headers["X-Handoff-Token"] = self.token
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"

        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with _NO_PROXY_OPENER.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            try:
                err_json = json.loads(err_body)
                msg = str(err_json.get("error") or err_body)
            except Exception:
                msg = err_body or str(exc)
            raise RuntimeError(f"Handoff API {exc.code}: {msg}") from exc
        except urllib.error.URLError as exc:
            raise ConnectionError(f"无法连接本机 Handoff 服务 ({self.base_url}): {exc.reason}") from exc

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/api/health")

    def list_accounts(self) -> list[dict[str, Any]]:
        state = self._request("GET", "/api/state")
        accounts = state.get("accounts")
        return list(accounts) if isinstance(accounts, list) else []

    def _resolve_account(self, account: str) -> dict[str, Any]:
        query = (account or "").strip()
        if not query:
            raise ValueError("account 不能为空（请传入账号 ID、名称或邮箱）")
        accounts = self.list_accounts()
        q_low = query.lower()
        for key in ("id", "label", "email"):
            for acc in accounts:
                if str(acc.get(key) or "").strip().lower() == q_low:
                    return acc
        for acc in accounts:
            if q_low in str(acc.get("label") or "").lower() or q_low in str(acc.get("email") or "").lower():
                return acc
        raise KeyError(f"未找到匹配的独立窗口账号：{account}")

    def connect(
        self,
        account: str,
        *,
        mode: str = "normal",
        url: str | None = None,
        auto_close: bool = False,
    ) -> HandoffSession:
        """Launch or reuse an isolated browser window with CDP enabled and return its session handle."""
        acc = self._resolve_account(account)
        acc_id = str(acc["id"])
        body: dict[str, Any] = {"mode": mode, "enable_cdp": True}
        if url:
            body["url"] = url
        res = self._request("POST", f"/api/accounts/{acc_id}/launch", body)
        cdp_port = int(res.get("cdp_port") or 0)
        cdp_http = str(res.get("cdp_http") or (f"http://127.0.0.1:{cdp_port}" if cdp_port else ""))
        cdp_ws = str(res.get("cdp_ws") or "").strip() or _probe_cdp_ws(cdp_http)
        return HandoffSession(
            account_id=acc_id,
            label=str(acc.get("label") or acc_id),
            email=str(acc.get("email") or ""),
            browser=str(acc.get("browser") or "edge"),
            cdp_port=cdp_port,
            cdp_http=cdp_http,
            cdp_ws=cdp_ws,
            ai_readonly=bool(acc.get("ai_readonly")),
            ai_paused=bool(acc.get("ai_paused")),
            ai_allowed_domains=str(acc.get("ai_allowed_domains") or ""),
            reused=bool(res.get("reused")),
            auto_close=auto_close,
            _client=self,
        )

    def disconnect(self, account: str) -> dict[str, Any]:
        """Stop the isolated browser window for the specified account."""
        acc = self._resolve_account(account)
        return self._request("POST", f"/api/accounts/{acc['id']}/stop", {})

    def set_ai_guard(
        self,
        account: str,
        *,
        ai_readonly: bool | None = None,
        ai_paused: bool | None = None,
        ai_allowed_domains: str | list[str] | None = None,
    ) -> dict[str, Any]:
        """Configure AI read-only guard, pause state, or domain allowlist for an isolated window."""
        acc = self._resolve_account(account)
        payload: dict[str, Any] = {}
        if ai_readonly is not None:
            payload["ai_readonly"] = bool(ai_readonly)
        if ai_paused is not None:
            payload["ai_paused"] = bool(ai_paused)
        if ai_allowed_domains is not None:
            payload["ai_allowed_domains"] = ai_allowed_domains
        return self._request("POST", f"/api/accounts/{acc['id']}/ai-guard", payload)

    def list_bundles(self) -> list[dict[str, Any]]:
        res = self._request("GET", "/api/bundles")
        bundles = res.get("bundles")
        return list(bundles) if isinstance(bundles, list) else []

    def launch_bundle(
        self,
        tag: str,
        *,
        enable_cdp: bool = True,
        mode: str = "normal",
    ) -> dict[str, Any]:
        """Launch all isolated browser windows belonging to a tag group."""
        return self._request(
            "POST",
            "/api/bundles/launch",
            {"tag": tag, "enable_cdp": enable_cdp, "mode": mode},
        )

    def stop_bundle(self, tag: str) -> dict[str, Any]:
        """Stop all running isolated browser windows belonging to a tag group."""
        return self._request("POST", "/api/bundles/stop", {"tag": tag})

    def get_audit_feed(
        self,
        limit: int = 50,
        account_id: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": limit}
        if account_id:
            params["account_id"] = account_id
        res = self._request("GET", f"/api/audit-feed?{urlencode(params)}")
        events = res.get("events")
        return list(events) if isinstance(events, list) else []

    def list_ai_leases(self) -> list[dict[str, Any]]:
        res = self._request("GET", "/api/ai-leases")
        leases = res.get("leases")
        return list(leases) if isinstance(leases, list) else []

    def test_proxy(self, account: str) -> dict[str, Any]:
        """Measure TCP reachability and handshake latency for an isolated window's configured proxy."""
        acc = self._resolve_account(account)
        return self._request("POST", f"/api/accounts/{acc['id']}/test-proxy", {})

    def pause_all_ai(self) -> dict[str, Any]:
        """Emergency-stop AI access across all isolated browser windows."""
        return self._request("POST", "/api/ai-guard/pause-all", {})

    def resume_all_ai(self) -> dict[str, Any]:
        """Resume AI access across all isolated browser windows."""
        return self._request("POST", "/api/ai-guard/resume-all", {})

    def clear_idle_caches(self) -> dict[str, Any]:
        """Safely clear whitelisted temporary caches across all idle isolated windows without touching login state."""
        return self._request("POST", "/api/accounts/clear-cache/batch", {})

    def release_ai_lease(self, account: str) -> dict[str, Any]:
        acc = self._resolve_account(account)
        return self._request("DELETE", f"/api/accounts/{acc['id']}/ai-lease")

    def check_health(self, account: str) -> dict[str, Any]:
        """Zero-cookie login health check via localhost CDP page tab URL/title inspection."""
        acc = self._resolve_account(account)
        return self._request("POST", f"/api/accounts/{acc['id']}/health-check", {})
