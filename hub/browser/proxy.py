"""通用 HTTP / HTTPS / SOCKS5 代理校验、脱敏与连通性探测。

统一收口原 hub/proxy.py、hub/server.py(_probe_proxy_tcp) 与 hub/flclash.py 的通用探测逻辑，
对外输出永远脱敏代理用户名与密码。
"""

from __future__ import annotations

import base64
import http.client
import ipaddress
import re
import socket
import ssl
import struct
import time
from typing import Any
from urllib.parse import SplitResult, unquote, urlsplit

import httpx

ALLOWED_PROXY_SCHEMES = frozenset({"http", "https", "socks5", "socks5h"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_IP_PROBE_URL = (
    "http://ip-api.com/json/?fields=status,country,regionName,city,isp,query&lang=zh-CN"
)

_URL_USERINFO_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)[^/\s@]+@")


class _ProxyProbeError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def redact_proxy_url(value: Any) -> str:
    """将文本或 URL 中的 ``user:pass@`` 凭据掩码为 ``***@``，防止泄露至 API 或日志。"""
    text = "" if value is None else str(value)
    if not text or "@" not in text:
        return text
    redacted = _URL_USERINFO_RE.sub(r"\1***@", text)
    if redacted == text and "://" not in text:
        stripped = text.strip()
        if stripped and not any(ch.isspace() for ch in stripped):
            return "***@" + stripped.rsplit("@", 1)[1]
    return redacted


def proxy_has_auth(raw: Any) -> bool:
    """判断代理 URL 是否包含认证凭据。"""
    text = "" if raw is None else str(raw).strip()
    if not text or text.lower() == "direct":
        return False
    if "://" not in text:
        return "@" in text
    try:
        parsed = urlsplit(text)
    except ValueError:
        return "@" in text
    return parsed.username is not None or parsed.password is not None


def validate_proxy_url(raw: Any) -> str:
    """校验并规范化代理地址（支持空串继承、direct 直连与 http/https/socks5/socks5h）。"""
    text = "" if raw is None else str(raw).strip()
    if not text:
        return ""
    if text.lower() == "direct":
        return "direct"
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("代理地址不能包含空格或控制字符")
    if "://" not in text:
        raise ValueError("代理地址必须包含协议前缀，支持 http://、https://、socks5://、socks5h://（或填写 direct）")
    try:
        parsed = urlsplit(text)
    except ValueError as exc:
        raise ValueError(f"代理地址格式无效：{exc}") from exc
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_PROXY_SCHEMES:
        raise ValueError(f"不支持的代理协议「{parsed.scheme}」，仅支持 http://、https://、socks5://、socks5h://")
    if not (parsed.hostname or "").strip():
        raise ValueError("代理地址缺少有效的主机名或 IP")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("代理端口无效，必须在 1~65535 之间") from exc
    if port is None or port < 1 or port > 65535:
        raise ValueError("代理地址必须包含有效端口（1~65535），例如 http://127.0.0.1:7890")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("代理地址不应包含路径、查询参数或锚点")
    return f"{scheme}://{parsed.netloc}"


def format_chromium_proxy_arg(proxy_url: str) -> str:
    """将 ``socks5h://`` 转换为 Chromium 支持的 ``socks5://``。"""
    cleaned = (proxy_url or "").strip()
    if cleaned.lower().startswith("socks5h://"):
        return "socks5://" + cleaned[len("socks5h://") :]
    return cleaned


def probe_tcp_port(host: str, port: int, timeout: float = 0.6) -> tuple[bool, float]:
    """轻量检测目标主机端口 TCP 是否可达，返回 (可达布尔值, 延迟毫秒)。"""
    h = (host or "").strip()
    if not h or not (1 <= int(port) <= 65535):
        return False, 0.0
    t0 = time.perf_counter()
    try:
        with socket.create_connection((h, int(port)), timeout=timeout):
            return True, round((time.perf_counter() - t0) * 1000.0, 1)
    except OSError:
        return False, 0.0


def probe_proxy_tcp(raw_proxy: str, timeout: float = 3.0) -> dict[str, Any]:
    """检测代理地址 TCP 握手连通性与延迟（绝不返回凭据）。"""
    safe_proxy = redact_proxy_url(raw_proxy)
    parsed = urlsplit(raw_proxy)
    host = (parsed.hostname or "").strip()
    scheme_low = (parsed.scheme or "").lower()
    port_num = parsed.port or (1080 if scheme_low.startswith("socks") else 8080)
    if not host or not (1 <= port_num <= 65535):
        return {
            "mode": "proxy",
            "reachable": False,
            "latency_ms": 0.0,
            "proxy_display": safe_proxy,
            "error": "代理地址格式无效",
        }
    ok, latency = probe_tcp_port(host, port_num, timeout=timeout)
    return {
        "mode": "proxy",
        "reachable": ok,
        "latency_ms": latency,
        "proxy_display": safe_proxy,
        "error": "" if ok else "代理不可达",
    }


def _http_get_via_httpx(target_url: str, proxy_url: str | None, timeout: float) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "trust_env": False,
        "headers": {"User-Agent": "Handoff/1.0"},
    }
    if proxy_url:
        kwargs["proxy"] = proxy_url
    try:
        with httpx.Client(**kwargs) as client:
            resp = client.get(target_url)
            if resp.status_code == 407:
                raise _ProxyProbeError("PROXY_AUTH_FAILED", "代理认证失败（HTTP 407），请检查用户名和密码")
            if resp.status_code < 200 or resp.status_code >= 300:
                raise _ProxyProbeError("PROXY_TEST_FAILED", f"代理返回异常状态码 HTTP {resp.status_code}")
            return resp.json()
    except _ProxyProbeError:
        raise
    except httpx.ProxyError as exc:
        msg = str(exc)
        if "407" in msg:
            raise _ProxyProbeError("PROXY_AUTH_FAILED", "代理认证失败（HTTP 407）") from exc
        raise _ProxyProbeError("PROXY_UNREACHABLE", f"无法连接到代理：{redact_proxy_url(msg)}") from exc
    except httpx.ConnectError as exc:
        raise _ProxyProbeError("PROXY_UNREACHABLE", f"连接失败：{redact_proxy_url(str(exc))}") from exc
    except httpx.TimeoutException as exc:
        raise _ProxyProbeError("PROXY_TEST_FAILED", "通过代理连接超时") from exc


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    buf = bytearray()
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            raise EOFError("代理连接意外断开")
        buf.extend(chunk)
    return bytes(buf)


def _encode_socks5_addr(host: str) -> bytes:
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        host_bytes = host.encode("idna")
        if len(host_bytes) > 255:
            raise _ProxyProbeError("PROXY_TEST_FAILED", "目标主机名过长")
        return b"\x03" + bytes([len(host_bytes)]) + host_bytes
    return (b"\x01" if isinstance(ip_obj, ipaddress.IPv4Address) else b"\x04") + ip_obj.packed


def _socks5_get_json(parsed_proxy: SplitResult, target_url: str, timeout: float) -> dict[str, Any]:
    import json

    proxy_host = parsed_proxy.hostname or ""
    proxy_port = int(parsed_proxy.port or 1080)
    target = urlsplit(target_url)
    target_host = target.hostname or ""
    target_port = target.port or (443 if target.scheme == "https" else 80)
    target_path = (target.path or "/") + (f"?{target.query}" if target.query else "")

    sock: socket.socket | None = None
    try:
        sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
        sock.settimeout(timeout)
        has_auth = parsed_proxy.username is not None or parsed_proxy.password is not None
        sock.sendall(b"\x05\x02\x00\x02" if has_auth else b"\x05\x01\x00")
        ver, method = _recv_exact(sock, 2)
        if ver != 5:
            raise _ProxyProbeError("PROXY_TEST_FAILED", "SOCKS5 握手失败：目标端口不是 SOCKS5 代理")
        if method == 0xFF:
            raise _ProxyProbeError("PROXY_AUTH_FAILED", "SOCKS5 代理拒绝认证方式")
        if method == 0x02:
            ub = unquote(parsed_proxy.username or "").encode("utf-8")[:255]
            pb = unquote(parsed_proxy.password or "").encode("utf-8")[:255]
            sock.sendall(b"\x01" + bytes([len(ub)]) + ub + bytes([len(pb)]) + pb)
            aver, astatus = _recv_exact(sock, 2)
            if aver != 1 or astatus != 0:
                raise _ProxyProbeError("PROXY_AUTH_FAILED", "SOCKS5 代理用户名或密码验证失败")
        elif method != 0x00:
            raise _ProxyProbeError("PROXY_AUTH_FAILED", f"不支持的 SOCKS5 认证方式：{method}")

        sock.sendall(b"\x05\x01\x00" + _encode_socks5_addr(target_host) + struct.pack("!H", target_port))
        rver, rep, _rsv, atyp = _recv_exact(sock, 4)
        if rver != 5 or rep != 0x00:
            raise _ProxyProbeError("PROXY_TEST_FAILED", f"SOCKS5 连接目标失败（状态码 {rep}）")
        if atyp == 0x01:
            _recv_exact(sock, 6)
        elif atyp == 0x03:
            _recv_exact(sock, _recv_exact(sock, 1)[0] + 2)
        elif atyp == 0x04:
            _recv_exact(sock, 18)

        active: socket.socket = sock
        if target.scheme == "https":
            active = ssl.create_default_context().wrap_socket(sock, server_hostname=target_host)
            sock = active
        req = f"GET {target_path} HTTP/1.1\r\nHost: {target_host}\r\nUser-Agent: Handoff/1.0\r\nConnection: close\r\n\r\n"
        active.sendall(req.encode("ascii"))
        resp = http.client.HTTPResponse(active)
        resp.begin()
        body = resp.read()
        if resp.status < 200 or resp.status >= 300:
            raise _ProxyProbeError("PROXY_TEST_FAILED", f"出口检测返回异常状态码 HTTP {resp.status}")
        return json.loads(body.decode("utf-8"))
    except _ProxyProbeError:
        raise
    except (OSError, EOFError, ValueError) as exc:
        raise _ProxyProbeError("PROXY_TEST_FAILED", f"SOCKS5 代理检测失败：{redact_proxy_url(str(exc))}") from exc
    finally:
        if sock is not None:
            sock.close()


def test_proxy_connectivity(
    proxy_url: str,
    timeout: float = 6.0,
    mode: str = "",
    probe_url: str = DEFAULT_IP_PROBE_URL,
) -> dict[str, Any]:
    """检测直连 / HTTP / HTTPS / SOCKS5 代理连通性与出口 IP（零凭据泄露）。"""
    validated = validate_proxy_url(proxy_url)
    t0 = time.monotonic()
    is_direct = not validated or validated == "direct"
    eff_mode = mode or ("direct" if is_direct else "custom")
    display = "direct" if is_direct else redact_proxy_url(validated)

    try:
        if is_direct:
            data = _http_get_via_httpx(probe_url, None, timeout)
        else:
            parsed = urlsplit(validated)
            host = (parsed.hostname or "").strip().lower()
            port = int(parsed.port or 0)
            if host in LOOPBACK_HOSTS and not probe_tcp_port(host, port, timeout=min(1.0, timeout))[0]:
                raise _ProxyProbeError("PROXY_UNREACHABLE", f"本地代理 {host}:{port} 未运行或无法连接")
            if parsed.scheme in ("http", "https"):
                data = _http_get_via_httpx(probe_url, validated, timeout)
            else:
                data = _socks5_get_json(parsed, probe_url, timeout)
        latency_ms = int((time.monotonic() - t0) * 1000)
        if data.get("status") == "success":
            return {
                "ok": True,
                "mode": eff_mode,
                "proxy": display,
                "latency_ms": latency_ms,
                "ip": str(data.get("query") or ""),
                "country": str(data.get("country") or ""),
                "region": str(data.get("regionName") or ""),
                "city": str(data.get("city") or ""),
                "isp": str(data.get("isp") or ""),
            }
        return {"ok": False, "mode": eff_mode, "proxy": display, "latency_ms": latency_ms, "code": "PROXY_TEST_FAILED", "error": "出口 IP 查询返回异常"}
    except _ProxyProbeError as exc:
        return {"ok": False, "mode": eff_mode, "proxy": display, "latency_ms": int((time.monotonic() - t0) * 1000), "code": exc.code, "error": redact_proxy_url(str(exc))}
    except Exception as exc:
        return {"ok": False, "mode": eff_mode, "proxy": display, "latency_ms": int((time.monotonic() - t0) * 1000), "code": "PROXY_TEST_FAILED", "error": redact_proxy_url(f"代理检测失败：{exc}")}


def probe_proxy_exit_ip(host: str, port: str | int, timeout: float = 6.0) -> dict[str, Any]:
    """兼容通用默认代理出口 IP 检测接口（原 flclash.probe_proxy_exit_ip）。"""
    h = (host or "").strip()
    p = str(port or "").strip()
    proxy_url = f"http://{h}:{p}" if h and p else "direct"
    return test_proxy_connectivity(proxy_url, timeout=timeout, mode="proxy" if h and p else "direct")


def check_local_proxy_online(host: str, port: str | int, timeout: float = 0.25) -> bool:
    """快速检查默认本地代理端口是否在线。"""
    h = (host or "").strip()
    if not h:
        return False
    try:
        p = int(str(port or "").strip())
    except ValueError:
        return False
    ok, _ = probe_tcp_port(h, p, timeout=timeout)
    return ok
