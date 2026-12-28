"""零抖动本地 CDP 原生截图模块（绕过 Playwright scale='css' 导致的高分屏缩放闪烁）。

原理：
- `@playwright/mcp` 的 `browser_take_screenshot` 默认传 `scale: 'css'`，在 Windows 高分屏
  （125% / 150% DPI）下会先调用 `Emulation.setDeviceMetricsOverride(deviceScaleFactor=1)`
  再恢复，导致浏览器页面每次截图时明显闪缩一下；
- 直接对本地 `127.0.0.1` CDP 页面目标发送 `Page.captureScreenshot`，不改动任何视口与 DPI
  仿真参数，彻底消除缩放抖动并显著降低截图延迟。
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import struct
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx


def _build_ws_text_frame(text: str) -> bytes:
    """构造 RFC 6455 客户端掩码文本帧。"""
    payload = text.encode("utf-8")
    mask = os.urandom(4)
    length = len(payload)
    header = bytearray([0x81])
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return bytes(header) + masked


async def _read_ws_message(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    """读取一条完整的 RFC 6455 消息（支持 64-bit 大帧与分片续帧）。"""
    chunks: list[bytes] = []
    first_opcode = 0
    while True:
        head = await reader.readexactly(2)
        b0, b1 = head[0], head[1]
        fin = bool(b0 & 0x80)
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        length = b1 & 0x7F
        if length == 126:
            (length,) = struct.unpack("!H", await reader.readexactly(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", await reader.readexactly(8))
        mask_key = await reader.readexactly(4) if masked else b""
        data = await reader.readexactly(length) if length else b""
        if masked:
            data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
        if opcode == 0x8:  # Close
            return 0x8, data
        if opcode in (0x9, 0xA):  # Ping / Pong
            continue
        if first_opcode == 0:
            first_opcode = opcode
        chunks.append(data)
        if fin:
            return first_opcode, b"".join(chunks)


def _select_active_page_ws(cdp_http: str, timeout: float = 3.0) -> tuple[str, str]:
    """从本地 CDP `/json/list` 选取当前活跃的 page 目标，返回 (ws_url, page_url)。"""
    base = cdp_http.rstrip("/")
    with httpx.Client(trust_env=False, timeout=timeout) as client:
        resp = client.get(f"{base}/json/list")
        resp.raise_for_status()
        targets = resp.json()
    if not isinstance(targets, list):
        raise RuntimeError("CDP /json/list 返回格式异常")
    for item in targets:
        if not isinstance(item, dict):
            continue
        if item.get("type") != "page":
            continue
        url = str(item.get("url") or "")
        ws_url = str(item.get("webSocketDebuggerUrl") or "")
        if not ws_url or url.startswith("devtools://"):
            continue
        return ws_url, url
    raise RuntimeError("当前窗口没有可截图的活跃标签页")


async def _cdp_call_once(ws_url: str, method: str, params: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
    """对本地 `127.0.0.1` CDP WebSocket 发送单次命令并等待响应。"""
    parsed = urlparse(ws_url)
    host = parsed.hostname or ""
    if parsed.scheme != "ws" or host not in ("127.0.0.1", "localhost"):
        raise RuntimeError(f"拒绝连接非本地 CDP 地址: {ws_url}")
    port = parsed.port or 80
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port, limit=64 * 1024 * 1024),
        timeout=timeout,
    )
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        writer.write(req.encode("ascii"))
        await writer.drain()

        raw_headers = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout)
        status_line = raw_headers.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
        if "101" not in status_line:
            raise RuntimeError(f"CDP WebSocket 握手失败: {status_line}")

        payload = json.dumps({"id": 1, "method": method, "params": params}, ensure_ascii=False)
        writer.write(_build_ws_text_frame(payload))
        await writer.drain()

        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            rem = deadline - loop.time()
            if rem <= 0:
                raise TimeoutError(f"CDP 调用 {method} 超时")
            opcode, msg_bytes = await asyncio.wait_for(_read_ws_message(reader), timeout=rem)
            if opcode == 0x8:
                raise RuntimeError("CDP WebSocket 连接已关闭")
            if opcode != 0x1:
                continue
            try:
                msg = json.loads(msg_bytes.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if msg.get("id") == 1:
                if "error" in msg:
                    err = msg["error"]
                    raise RuntimeError(err.get("message") if isinstance(err, dict) else str(err))
                return msg.get("result") or {}
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def capture_cdp_screenshot(
    cdp_http: str,
    *,
    image_type: str = "png",
    full_page: bool = False,
    filename: str | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """原生 CDP 截图（不改 DPI / 视口），返回 base64 数据与元信息。"""
    fmt = "jpeg" if str(image_type or "").strip().lower() in ("jpg", "jpeg") else "png"
    mime_type = "image/jpeg" if fmt == "jpeg" else "image/png"
    ws_url, page_url = await asyncio.to_thread(_select_active_page_ws, cdp_http, min(timeout, 5.0))
    params: dict[str, Any] = {"format": fmt}
    if fmt == "jpeg":
        params["quality"] = 90
    if full_page:
        params["captureBeyondViewport"] = True
    result = await _cdp_call_once(ws_url, "Page.captureScreenshot", params, timeout=timeout)
    b64_data = str(result.get("data") or "")
    if not b64_data:
        raise RuntimeError("CDP Page.captureScreenshot 返回空数据")

    saved_path = ""
    if filename and str(filename).strip():
        out_path = Path(str(filename).strip())
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(base64.b64decode(b64_data))
        saved_path = str(out_path)

    return {
        "data": b64_data,
        "mime_type": mime_type,
        "format": fmt,
        "page_url": page_url,
        "saved_path": saved_path,
        "full_page": bool(full_page),
    }
