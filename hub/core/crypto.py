"""跨平台本地密钥加密、便携备份（.ghub）加解密、2FA TOTP 计算与自动清空剪贴板。

安全兼容红线：
- Windows DPAPI entropy 固定为 ``GoogleAccountHub::DPAPI::v1``，绝不可修改；
- 便携加密包（.ghub）格式与 AAD 固定为 ``GoogleAccountHub::Portable::v1``，保证旧备份可解密。
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import os
import shutil
import struct
import subprocess
import threading
import time
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

_IS_WIN = sys.platform == "win32"
_IS_MAC = sys.platform == "darwin"

_ENTROPY_BYTES = b"GoogleAccountHub::DPAPI::v1"
_LOCAL_GCM_PREFIX = "gcm1:"
_LOCAL_GCM_AAD = b"GoogleAccountHub::LocalMaster::v1"
_PORTABLE_AAD = b"GoogleAccountHub::Portable::v1"

if _IS_WIN:
    import ctypes.wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    _crypt32 = ctypes.WinDLL("crypt32")
    _kernel32 = ctypes.WinDLL("kernel32")
    _user32 = ctypes.WinDLL("user32")
    _CRYPTPROTECT_UI_FORBIDDEN = 0x01

    def _make_blob(data: bytes) -> tuple[_DATA_BLOB, Any]:
        if not data:
            return _DATA_BLOB(0, None), None
        buf = ctypes.create_string_buffer(data, len(data))
        blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        return blob, buf


_MAC_KEYCHAIN_SERVICE = "GoogleAccountHub"
_MAC_KEYCHAIN_ACCOUNT = "master_key"
_MAC_ITEM_NOT_FOUND = 44
_unix_key_lock = threading.Lock()
_unix_key_cache: bytes | None = None


def _linux_keyfile_path() -> Path:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "google-account-hub"
    cfg.mkdir(parents=True, exist_ok=True)
    return cfg / ".master.key"


def _decode_master_key(raw_b64: str, source: str) -> bytes:
    try:
        key = base64.b64decode(raw_b64.strip(), validate=True)
    except Exception as exc:
        raise RuntimeError(f"本地主密钥已损坏（{source}），已停止以免覆盖。请从备份恢复后重试。") from exc
    if len(key) != 32:
        raise RuntimeError(f"本地主密钥长度异常（{source}），已停止以免覆盖。请从备份恢复后重试。")
    return key


def _read_unix_keyfile(key_path: Path) -> bytes | None:
    if not key_path.exists():
        return None
    try:
        text = key_path.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"无法读取本地主密钥文件 {key_path}: {exc}") from exc
    return _decode_master_key(text, str(key_path))


def _create_unix_keyfile(key_path: Path) -> bytes:
    new_key = os.urandom(32)
    try:
        fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = _read_unix_keyfile(key_path)
        if existing is None:
            raise RuntimeError(f"本地主密钥文件状态异常: {key_path}")
        return existing
    try:
        os.write(fd, base64.b64encode(new_key))
    finally:
        os.close(fd)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        return new_key
    return new_key


def _load_or_create_unix_master_key() -> bytes:
    key_path = _linux_keyfile_path()
    if _IS_MAC and shutil.which("security"):
        try:
            res = subprocess.run(
                ["security", "find-generic-password", "-s", _MAC_KEYCHAIN_SERVICE, "-a", _MAC_KEYCHAIN_ACCOUNT, "-w"],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except Exception as exc:
            raise RuntimeError(f"无法读取 macOS 钥匙串中的主密钥: {exc}") from exc
        if res.returncode == 0:
            return _decode_master_key(res.stdout, "macOS 钥匙串")
        if res.returncode != _MAC_ITEM_NOT_FOUND:
            raise RuntimeError(f"无法读取 macOS 钥匙串中的主密钥（exit {res.returncode}）")
        existing = _read_unix_keyfile(key_path)
        if existing is not None:
            return existing
        new_key = os.urandom(32)
        b64 = base64.b64encode(new_key).decode("ascii")
        try:
            add_res = subprocess.run(
                ["security", "add-generic-password", "-s", _MAC_KEYCHAIN_SERVICE, "-a", _MAC_KEYCHAIN_ACCOUNT, "-w", b64],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if add_res.returncode == 0:
                return new_key
        except (OSError, subprocess.SubprocessError):
            # 钥匙串不可写时回退到 0600 密钥文件
            return _create_unix_keyfile(key_path)
    existing = _read_unix_keyfile(key_path)
    return existing if existing is not None else _create_unix_keyfile(key_path)


def _get_or_create_unix_master_key() -> bytes:
    global _unix_key_cache
    with _unix_key_lock:
        if _unix_key_cache is None:
            _unix_key_cache = _load_or_create_unix_master_key()
        return _unix_key_cache


def dpapi_encrypt(plaintext: str) -> str:
    """使用当前系统用户的本机密钥加密 UTF-8 字符串（Windows DPAPI / Unix AES-GCM）。"""
    if not plaintext:
        return ""
    raw = plaintext.encode("utf-8")
    if _IS_WIN:
        in_blob, _in_buf = _make_blob(raw)
        ent_blob, _ent_buf = _make_blob(_ENTROPY_BYTES)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "GoogleAccountHub",
            ctypes.byref(ent_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise RuntimeError(f"DPAPI CryptProtectData failed (err={ctypes.GetLastError()})")
        try:
            encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return base64.b64encode(encrypted).decode("ascii")
        finally:
            _kernel32.LocalFree(out_blob.pbData)

    key = _get_or_create_unix_master_key()
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, raw, _LOCAL_GCM_AAD)
    return _LOCAL_GCM_PREFIX + base64.b64encode(nonce + ct).decode("ascii")


def dpapi_decrypt(ciphertext_b64: str) -> str:
    """解密本机加密密文并返回 UTF-8 明文。"""
    if not ciphertext_b64:
        return ""
    if ciphertext_b64.startswith(_LOCAL_GCM_PREFIX):
        blob = base64.b64decode(ciphertext_b64[len(_LOCAL_GCM_PREFIX):])
        nonce, ct = blob[:12], blob[12:]
        return AESGCM(_get_or_create_unix_master_key()).decrypt(nonce, ct, _LOCAL_GCM_AAD).decode("utf-8")
    if not _IS_WIN:
        raise RuntimeError("该密文由 Windows DPAPI 加密，请使用便携加密包 (.ghub) 跨平台迁移")

    raw = base64.b64decode(ciphertext_b64)
    in_blob, _in_buf = _make_blob(raw)
    ent_blob, _ent_buf = _make_blob(_ENTROPY_BYTES)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(ent_blob),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise RuntimeError(f"DPAPI CryptUnprotectData failed (err={ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8")
    finally:
        _kernel32.LocalFree(out_blob.pbData)


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=310_000).derive(
        passphrase.encode("utf-8")
    )


def encrypt_portable_bundle(payload: dict[str, Any], passphrase: str) -> dict[str, Any]:
    """使用用户口令将可序列化字典加密为便携 .ghub 备份包（AES-256-GCM）。"""
    if len(passphrase) < 6:
        raise ValueError("导出密码至少需要 6 位字符")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    plaintext = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, plaintext, _PORTABLE_AAD)
    return {
        "format": "google-account-hub-vault",
        "version": 1,
        "kdf": "pbkdf2-sha256-310000",
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ct).decode("ascii"),
    }


def decrypt_portable_bundle(bundle: dict[str, Any], passphrase: str) -> dict[str, Any]:
    """解密便携 .ghub 备份包并返回原始字典。"""
    if bundle.get("format") != "google-account-hub-vault":
        raise ValueError("无效的备份文件格式")
    salt = base64.b64decode(bundle["salt"])
    nonce = base64.b64decode(bundle["nonce"])
    ct = base64.b64decode(bundle["ciphertext"])
    key = _derive_key(passphrase, salt)
    try:
        plaintext = AESGCM(key).decrypt(nonce, ct, _PORTABLE_AAD)
    except Exception as exc:
        raise ValueError("解密失败：密码错误或文件已损坏") from exc
    return json.loads(plaintext.decode("utf-8"))


# ── RFC 6238 TOTP 生成 ───────────────────────────────────────────────────────


def normalize_totp_secret(raw_input: str) -> str:
    """从纯 Base32 字符串或 otpauth:// URI 中提取并规范化 TOTP 密钥。"""
    text = raw_input.strip()
    if not text:
        return ""
    if text.lower().startswith("otpauth://"):
        secrets_list = parse_qs(urlparse(text).query).get("secret", [])
        if not secrets_list:
            raise ValueError("otpauth:// 链接中未找到 secret 参数")
        text = secrets_list[0]
    cleaned = "".join(text.split()).replace("-", "").upper()
    pad = (-len(cleaned)) % 8
    try:
        base64.b32decode(cleaned + ("=" * pad), casefold=True)
    except Exception as exc:
        raise ValueError("无效的 2FA 密钥（必须是 Base32 字符串或 otpauth:// 链接）") from exc
    return cleaned


def generate_totp(secret: str, interval: int = 30, digits: int = 6, now: float | None = None) -> dict[str, int | str]:
    """生成当前 6 位动态验证码与剩余有效秒数。"""
    cleaned = normalize_totp_secret(secret)
    if not cleaned:
        return {"code": "", "remaining": 0, "period": interval}
    pad = (-len(cleaned)) % 8
    key = base64.b32decode(cleaned + ("=" * pad), casefold=True)
    ts = time.time() if now is None else now
    counter = int(ts // interval)
    remaining = interval - int(ts % interval)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return {"code": str(code_int % (10**digits)).zfill(digits), "remaining": remaining, "period": interval}


# ── 安全剪贴板（标记跳过历史记录 + 定时清空） ───────────────────────────────

_clip_lock = threading.Lock()
_clip_timer: threading.Timer | None = None

if _IS_WIN:
    _CF_UNICODETEXT = 13
    _GMEM_MOVEABLE = 0x0002
    _kernel32.GlobalAlloc.argtypes = [ctypes.wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = ctypes.wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = [ctypes.wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [ctypes.wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = ctypes.wintypes.BOOL
    _kernel32.GlobalFree.argtypes = [ctypes.wintypes.HGLOBAL]
    _kernel32.GlobalFree.restype = ctypes.wintypes.HGLOBAL
    _user32.OpenClipboard.argtypes = [ctypes.wintypes.HWND]
    _user32.OpenClipboard.restype = ctypes.wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = ctypes.wintypes.BOOL
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = ctypes.wintypes.BOOL
    _user32.SetClipboardData.argtypes = [ctypes.wintypes.UINT, ctypes.wintypes.HANDLE]
    _user32.SetClipboardData.restype = ctypes.wintypes.HANDLE
    _user32.GetClipboardData.argtypes = [ctypes.wintypes.UINT]
    _user32.GetClipboardData.restype = ctypes.wintypes.HANDLE
    _user32.RegisterClipboardFormatW.argtypes = [ctypes.wintypes.LPCWSTR]
    _user32.RegisterClipboardFormatW.restype = ctypes.wintypes.UINT

    _DWORD_ZERO = (0).to_bytes(4, "little")
    _SENSITIVE_CLIPBOARD_FORMATS: tuple[tuple[str, bytes], ...] = (
        ("ExcludeClipboardContentFromMonitorProcessing", _DWORD_ZERO),
        ("CanIncludeInClipboardHistory", _DWORD_ZERO),
        ("CanUploadToCloudClipboard", _DWORD_ZERO),
    )

    def _alloc_global(data: bytes) -> int:
        h_mem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, max(1, len(data)))
        if not h_mem:
            raise RuntimeError("GlobalAlloc failed")
        ptr = _kernel32.GlobalLock(h_mem)
        if not ptr:
            _kernel32.GlobalFree(h_mem)
            raise RuntimeError("GlobalLock failed")
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            _kernel32.GlobalUnlock(h_mem)
        return h_mem

    def _set_clipboard_handle(fmt: int, data: bytes) -> bool:
        h_mem = _alloc_global(data)
        if not _user32.SetClipboardData(fmt, h_mem):
            _kernel32.GlobalFree(h_mem)
            return False
        return True

    def _open_clipboard_with_retry(attempts: int = 10, delay: float = 0.03) -> bool:
        for i in range(attempts):
            if _user32.OpenClipboard(None):
                return True
            if i + 1 < attempts:
                time.sleep(delay)
        return False


def _set_clipboard_raw(text: str, exclude_from_history: bool = True) -> None:
    if _IS_WIN:
        data = (text + "\0").encode("utf-16-le")
        if not _open_clipboard_with_retry():
            raise RuntimeError("无法打开系统剪贴板")
        try:
            _user32.EmptyClipboard()
            if not _set_clipboard_handle(_CF_UNICODETEXT, data):
                raise RuntimeError("写入系统剪贴板失败")
            if exclude_from_history:
                for fmt_name, payload in _SENSITIVE_CLIPBOARD_FORMATS:
                    fmt = _user32.RegisterClipboardFormatW(fmt_name)
                    if fmt:
                        _set_clipboard_handle(fmt, payload)
        finally:
            _user32.CloseClipboard()
        return
    if _IS_MAC and shutil.which("pbcopy"):
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True, timeout=5)
        return
    if shutil.which("wl-copy"):
        subprocess.run(["wl-copy"], input=text.encode("utf-8"), check=True, timeout=5)
        return
    if shutil.which("xclip"):
        subprocess.run(["xclip", "-selection", "clipboard"], input=text.encode("utf-8"), check=True, timeout=5)
        return
    raise RuntimeError("当前系统未找到可用的剪贴板工具 (pbcopy / wl-copy / xclip)")


def _get_clipboard_raw() -> str | None:
    if _IS_WIN:
        if not _user32.OpenClipboard(None):
            return None
        try:
            h_data = _user32.GetClipboardData(_CF_UNICODETEXT)
            if not h_data:
                return None
            ptr = _kernel32.GlobalLock(h_data)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                _kernel32.GlobalUnlock(h_data)
        finally:
            _user32.CloseClipboard()
    try:
        if _IS_MAC and shutil.which("pbpaste"):
            return subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3).stdout
        if shutil.which("wl-paste"):
            return subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=3).stdout
        if shutil.which("xclip"):
            return subprocess.run(["xclip", "-selection", "clipboard", "-o"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _clear_clipboard_raw() -> None:
    if _IS_WIN:
        if _user32.OpenClipboard(None):
            try:
                _user32.EmptyClipboard()
            finally:
                _user32.CloseClipboard()
        return
    try:
        _set_clipboard_raw("")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return


def copy_secret_to_clipboard(text: str, clear_after_seconds: int = 30) -> None:
    """将敏感文本写入剪贴板（标记跳过历史/云同步），到期若未变更则自动清空。"""
    global _clip_timer
    with _clip_lock:
        if _clip_timer is not None:
            _clip_timer.cancel()
            _clip_timer = None
        _set_clipboard_raw(text)
        if clear_after_seconds > 0:
            def _clear_if_unchanged(expected: str) -> None:
                with _clip_lock:
                    try:
                        if _get_clipboard_raw() == expected:
                            _clear_clipboard_raw()
                    except (OSError, RuntimeError):
                        return

            _clip_timer = threading.Timer(clear_after_seconds, _clear_if_unchanged, args=(text,))
            _clip_timer.daemon = True
            _clip_timer.start()
