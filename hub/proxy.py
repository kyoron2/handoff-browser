"""Generic HTTP / HTTPS / SOCKS5 proxy validation, redaction, and connectivity testing."""

from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import re
import socket
import ssl
import struct
import time
import urllib.request
from typing import Any
from urllib.parse import SplitResult, unquote, urlsplit

ALLOWED_PROXY_SCHEMES = frozenset({"http", "https", "socks5", "socks5h"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_IP_PROBE_URL = (
    "http://ip-api.com/json/?fields=status,country,regionName,city,isp,query&lang=zh-CN"
)

_URL_USERINFO_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)[^/\s@]+@")
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class _ProxyProbeError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def redact_proxy_url(value: Any) -> str:
    """Mask `user:pass@` credentials in a proxy URL (or any text embedding URLs) as `***@`.

    Proxy credentials must never reach HTTP API responses, MCP output, or CLI listings.
    """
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
    """Return True if the proxy URL includes username/password credentials."""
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
    """Validate and normalize a per-account proxy URL.

    Allowed values:
    - ``""``: inherit global default proxy (or direct if none configured)
    - ``"direct"`` (case-insensitive): force direct connection, bypassing global/system proxy
    - ``http://``, ``https://``, ``socks5://``, ``socks5h://`` with valid host and explicit port (1..65535)
    """
    text = "" if raw is None else str(raw).strip()
    if not text:
        return ""
    if text.lower() == "direct":
        return "direct"

    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("代理地址不能包含空格或控制字符")

    if "://" not in text:
        raise ValueError(
            "代理地址必须包含协议前缀，支持 http://、https://、socks5://、socks5h://（或填写 direct）"
        )

    try:
        parsed = urlsplit(text)
    except ValueError as exc:
        raise ValueError(f"代理地址格式无效：{exc}") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_PROXY_SCHEMES:
        raise ValueError(
            f"不支持的代理协议「{parsed.scheme}」，仅支持 http://、https://、socks5://、socks5h://"
        )

    host = (parsed.hostname or "").strip()
    if not host:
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
    """Normalize a proxy URL for Chromium's ``--proxy-server`` flag.

    Chromium does not accept ``socks5h://`` (it resolves DNS remotely over ``socks5://`` automatically).
    """
    cleaned = (proxy_url or "").strip()
    if cleaned.lower().startswith("socks5h://"):
        return "socks5://" + cleaned[len("socks5h://") :]
    return cleaned


def sanitize_account_proxy_fields(acc: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of an account dict with ``proxy_url`` redacted and ``proxy_has_auth`` populated."""
    out = dict(acc)
    raw = str(out.get("proxy_url") or "")
    out["proxy_has_auth"] = proxy_has_auth(raw)
    out["proxy_url"] = redact_proxy_url(raw)
    return out


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    buf = bytearray()
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            raise EOFError("代理连接意外断开")
        buf.extend(chunk)
    return bytes(buf)


def _http_get_direct(target_url: str, timeout: float) -> bytes:
    req = urllib.request.Request(
        target_url,
        headers={"User-Agent": "Handoff/1.0", "Connection": "close"},
    )
    with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
        return resp.read()


def _http_get_via_http_proxy(parsed_proxy: SplitResult, target_url: str, timeout: float) -> bytes:
    proxy_host = parsed_proxy.hostname or ""
    proxy_port = int(parsed_proxy.port or 80)
    target = urlsplit(target_url)
    target_host = target.hostname or ""
    target_port = target.port or (443 if target.scheme == "https" else 80)
    target_path = target.path or "/"
    if target.query:
        target_path = f"{target_path}?{target.query}"

    proxy_headers: dict[str, str] = {}
    if parsed_proxy.username is not None or parsed_proxy.password is not None:
        user = unquote(parsed_proxy.username or "")
        pwd = unquote(parsed_proxy.password or "")
        token = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
        proxy_headers["Proxy-Authorization"] = f"Basic {token}"

    conn: http.client.HTTPConnection
    if parsed_proxy.scheme == "https":
        conn = http.client.HTTPSConnection(
            proxy_host,
            proxy_port,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
    else:
        conn = http.client.HTTPConnection(proxy_host, proxy_port, timeout=timeout)

    try:
        req_headers = {"User-Agent": "Handoff/1.0", "Connection": "close"}
        if target.scheme == "https":
            conn.set_tunnel(target_host, target_port, headers=proxy_headers or None)
            conn.request("GET", target_path, headers=req_headers)
        else:
            req_headers.update(proxy_headers)
            conn.request("GET", target_url, headers=req_headers)

        resp = conn.getresponse()
        body = resp.read()
        if resp.status == 407:
            raise _ProxyProbeError("PROXY_AUTH_FAILED", "代理认证失败（HTTP 407），请检查用户名和密码")
        if resp.status < 200 or resp.status >= 300:
            raise _ProxyProbeError("PROXY_TEST_FAILED", f"代理返回异常状态码 HTTP {resp.status}")
        return body
    except _ProxyProbeError:
        raise
    except ConnectionRefusedError as exc:
        raise _ProxyProbeError(
            "PROXY_UNREACHABLE", f"无法连接到代理 {proxy_host}:{proxy_port}"
        ) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise _ProxyProbeError(
            "PROXY_TEST_FAILED", f"通过代理连接超时（{proxy_host}:{proxy_port}）"
        ) from exc
    except OSError as exc:
        raise _ProxyProbeError("PROXY_TEST_FAILED", f"代理连接失败：{exc}") from exc
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _encode_socks5_addr(host: str) -> bytes:
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        host_bytes = host.encode("idna")
        if len(host_bytes) > 255:
            raise _ProxyProbeError("PROXY_TEST_FAILED", "目标主机名过长")
        return b"\x03" + bytes([len(host_bytes)]) + host_bytes

    if isinstance(ip_obj, ipaddress.IPv4Address):
        return b"\x01" + ip_obj.packed
    return b"\x04" + ip_obj.packed


def _http_get_via_socks5_proxy(parsed_proxy: SplitResult, target_url: str, timeout: float) -> bytes:
    proxy_host = parsed_proxy.hostname or ""
    proxy_port = int(parsed_proxy.port or 1080)
    target = urlsplit(target_url)
    target_host = target.hostname or ""
    target_port = target.port or (443 if target.scheme == "https" else 80)
    target_path = target.path or "/"
    if target.query:
        target_path = f"{target_path}?{target.query}"

    sock: socket.socket | None = None
    try:
        sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
        sock.settimeout(timeout)

        has_auth = parsed_proxy.username is not None or parsed_proxy.password is not None
        if has_auth:
            sock.sendall(b"\x05\x02\x00\x02")
        else:
            sock.sendall(b"\x05\x01\x00")

        ver, method = _recv_exact(sock, 2)
        if ver != 5:
            raise _ProxyProbeError("PROXY_TEST_FAILED", "SOCKS5 握手失败：目标端口不是 SOCKS5 代理")
        if method == 0xFF:
            raise _ProxyProbeError(
                "PROXY_AUTH_FAILED", "SOCKS5 代理拒绝认证方式，请确认是否需要用户名和密码"
            )
        if method == 0x02:
            user_b = unquote(parsed_proxy.username or "").encode("utf-8")[:255]
            pass_b = unquote(parsed_proxy.password or "").encode("utf-8")[:255]
            sock.sendall(b"\x01" + bytes([len(user_b)]) + user_b + bytes([len(pass_b)]) + pass_b)
            aver, astatus = _recv_exact(sock, 2)
            if aver != 1 or astatus != 0:
                raise _ProxyProbeError("PROXY_AUTH_FAILED", "SOCKS5 代理用户名或密码验证失败")
        elif method != 0x00:
            raise _ProxyProbeError("PROXY_AUTH_FAILED", f"不支持的 SOCKS5 认证方式：{method}")

        addr_payload = _encode_socks5_addr(target_host)
        sock.sendall(b"\x05\x01\x00" + addr_payload + struct.pack("!H", target_port))

        rver, rep, _rsv, atyp = _recv_exact(sock, 4)
        if rver != 5 or rep != 0x00:
            raise _ProxyProbeError("PROXY_TEST_FAILED", f"SOCKS5 代理连接目标失败（状态码 {rep}）")
        if atyp == 0x01:
            _recv_exact(sock, 6)
        elif atyp == 0x03:
            domain_len = _recv_exact(sock, 1)[0]
            _recv_exact(sock, domain_len + 2)
        elif atyp == 0x04:
            _recv_exact(sock, 18)
        else:
            raise _ProxyProbeError("PROXY_TEST_FAILED", f"SOCKS5 响应地址类型异常：{atyp}")

        active_sock: socket.socket = sock
        if target.scheme == "https":
            ctx = ssl.create_default_context()
            active_sock = ctx.wrap_socket(sock, server_hostname=target_host)
            sock = active_sock

        host_hdr = target_host
        if (target.scheme == "http" and target_port != 80) or (
            target.scheme == "https" and target_port != 443
        ):
            host_hdr = f"{target_host}:{target_port}"

        req_bytes = (
            f"GET {target_path} HTTP/1.1\r\n"
            f"Host: {host_hdr}\r\n"
            f"User-Agent: Handoff/1.0\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        active_sock.sendall(req_bytes)

        resp = http.client.HTTPResponse(active_sock)
        resp.begin()
        body = resp.read()
        if resp.status < 200 or resp.status >= 300:
            raise _ProxyProbeError("PROXY_TEST_FAILED", f"出口检测返回异常状态码 HTTP {resp.status}")
        return body
    except _ProxyProbeError:
        raise
    except ConnectionRefusedError as exc:
        raise _ProxyProbeError(
            "PROXY_UNREACHABLE", f"无法连接到代理 {proxy_host}:{proxy_port}"
        ) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise _ProxyProbeError(
            "PROXY_TEST_FAILED", f"通过 SOCKS5 代理连接超时（{proxy_host}:{proxy_port}）"
        ) from exc
    except (EOFError, OSError) as exc:
        raise _ProxyProbeError("PROXY_TEST_FAILED", f"SOCKS5 代理连接失败：{exc}") from exc
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def test_proxy_connectivity(
    proxy_url: str,
    timeout: float = 6.0,
    mode: str = "",
    probe_url: str = DEFAULT_IP_PROBE_URL,
) -> dict[str, Any]:
    """Test direct, HTTP/HTTPS, or SOCKS5/SOCKS5H proxy connectivity and exit IP.

    Raises ``ValueError`` if ``proxy_url`` is malformed. Never leaks credentials in output.
    """
    validated = validate_proxy_url(proxy_url)
    t0 = time.monotonic()

    if not validated or validated == "direct":
        effective_mode = mode or "direct"
        try:
            raw_body = _http_get_direct(probe_url, timeout=timeout)
            latency_ms = int((time.monotonic() - t0) * 1000)
            data = json.loads(raw_body.decode("utf-8"))
            if data.get("status") == "success":
                return {
                    "ok": True,
                    "mode": effective_mode,
                    "proxy": "direct",
                    "latency_ms": latency_ms,
                    "ip": str(data.get("query") or ""),
                    "country": str(data.get("country") or ""),
                    "region": str(data.get("regionName") or ""),
                    "city": str(data.get("city") or ""),
                    "isp": str(data.get("isp") or ""),
                }
            return {
                "ok": False,
                "mode": effective_mode,
                "proxy": "direct",
                "latency_ms": latency_ms,
                "code": "PROXY_TEST_FAILED",
                "error": "出口 IP 查询返回异常",
            }
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": False,
                "mode": effective_mode,
                "proxy": "direct",
                "latency_ms": latency_ms,
                "code": "PROXY_TEST_FAILED",
                "error": redact_proxy_url(f"直连检测失败：{exc}"),
            }

    effective_mode = mode or "custom"
    redacted = redact_proxy_url(validated)
    parsed = urlsplit(validated)
    host = (parsed.hostname or "").strip().lower()
    port = int(parsed.port or 0)

    if host in LOOPBACK_HOSTS:
        try:
            with socket.create_connection((host, port), timeout=min(1.0, timeout)):
                pass
        except OSError:
            latency_ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": False,
                "mode": effective_mode,
                "proxy": redacted,
                "latency_ms": latency_ms,
                "code": "PROXY_UNREACHABLE",
                "error": f"本地代理 {host}:{port} 未运行或无法连接，请先启动代理客户端",
            }

    try:
        if parsed.scheme in ("http", "https"):
            raw_body = _http_get_via_http_proxy(parsed, probe_url, timeout=timeout)
        else:
            raw_body = _http_get_via_socks5_proxy(parsed, probe_url, timeout=timeout)

        latency_ms = int((time.monotonic() - t0) * 1000)
        data = json.loads(raw_body.decode("utf-8"))
        if data.get("status") == "success":
            return {
                "ok": True,
                "mode": effective_mode,
                "proxy": redacted,
                "latency_ms": latency_ms,
                "ip": str(data.get("query") or ""),
                "country": str(data.get("country") or ""),
                "region": str(data.get("regionName") or ""),
                "city": str(data.get("city") or ""),
                "isp": str(data.get("isp") or ""),
            }
        return {
            "ok": False,
            "mode": effective_mode,
            "proxy": redacted,
            "latency_ms": latency_ms,
            "code": "PROXY_TEST_FAILED",
            "error": "出口 IP 查询返回异常",
        }
    except _ProxyProbeError as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": False,
            "mode": effective_mode,
            "proxy": redacted,
            "latency_ms": latency_ms,
            "code": exc.code,
            "error": redact_proxy_url(str(exc)),
        }
    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": False,
            "mode": effective_mode,
            "proxy": redacted,
            "latency_ms": latency_ms,
            "code": "PROXY_TEST_FAILED",
            "error": redact_proxy_url(f"通过代理查询出口 IP 失败：{exc}"),
        }
