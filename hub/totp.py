"""Pure-Python RFC 6238 TOTP (Google Authenticator compatible) generator."""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time
from urllib.parse import parse_qs, urlparse


def normalize_totp_secret(raw_input: str) -> str:
    """Extract and normalize Base32 secret from raw secret or otpauth:// URI."""
    text = raw_input.strip()
    if not text:
        return ""
    if text.lower().startswith("otpauth://"):
        parsed = urlparse(text)
        qs = parse_qs(parsed.query)
        secrets = qs.get("secret", [])
        if not secrets:
            raise ValueError("otpauth:// 链接中未找到 secret 参数")
        text = secrets[0]
    cleaned = "".join(text.split()).replace("-", "").upper()
    # Validate Base32
    pad = (-len(cleaned)) % 8
    try:
        base64.b32decode(cleaned + ("=" * pad), casefold=True)
    except Exception as exc:
        raise ValueError("无效的 2FA 密钥（必须是 Base32 字符串或 otpauth:// 链接）") from exc
    return cleaned


def generate_totp(secret: str, interval: int = 30, digits: int = 6, now: float | None = None) -> dict[str, int | str]:
    """Generate current TOTP code and remaining seconds."""
    cleaned = normalize_totp_secret(secret)
    if not cleaned:
        return {"code": "", "remaining": 0, "period": interval}
    pad = (-len(cleaned)) % 8
    key = base64.b32decode(cleaned + ("=" * pad), casefold=True)
    ts = time.time() if now is None else now
    counter = int(ts // interval)
    remaining = interval - int(ts % interval)

    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    code = str(code_int % (10**digits)).zfill(digits)
    return {"code": code, "remaining": remaining, "period": interval}
