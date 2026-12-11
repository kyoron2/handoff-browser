"""Cross-platform local secret encryption (Windows DPAPI / macOS Keychain+AES-GCM / Linux keyfile+AES-GCM),
portable AES-GCM vault export, and auto-clearing clipboard."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

_IS_WIN = sys.platform == "win32"
_IS_MAC = sys.platform == "darwin"

# ── Local OS-Bound Secret Encryption ────────────────────────────────────────

_ENTROPY_BYTES = b"GoogleAccountHub::DPAPI::v1"
_LOCAL_GCM_PREFIX = "gcm1:"
_LOCAL_GCM_AAD = b"GoogleAccountHub::LocalMaster::v1"

if _IS_WIN:
    import ctypes.wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _user32 = ctypes.windll.user32
    _CRYPTPROTECT_UI_FORBIDDEN = 0x01

    def _make_blob(data: bytes) -> tuple[_DATA_BLOB, Any]:
        if not data:
            return _DATA_BLOB(0, None), None
        buf = ctypes.create_string_buffer(data, len(data))
        blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        return blob, buf


def _linux_keyfile_path() -> Path:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "google-account-hub"
    cfg.mkdir(parents=True, exist_ok=True)
    return cfg / ".master.key"


def _get_or_create_unix_master_key() -> bytes:
    """Retrieve or generate a 32-byte local master key (macOS Keychain or Linux 0600 keyfile)."""
    if _IS_MAC and shutil.which("security"):
        try:
            res = subprocess.run(
                ["security", "find-generic-password", "-s", "GoogleAccountHub", "-a", "master_key", "-w"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode == 0 and res.stdout.strip():
                key = base64.b64decode(res.stdout.strip())
                if len(key) == 32:
                    return key
            new_key = os.urandom(32)
            b64 = base64.b64encode(new_key).decode("ascii")
            add_res = subprocess.run(
                ["security", "add-generic-password", "-U", "-s", "GoogleAccountHub", "-a", "master_key", "-w", b64],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if add_res.returncode == 0:
                return new_key
        except Exception:
            pass

    key_path = _linux_keyfile_path()
    if key_path.exists():
        raw = base64.b64decode(key_path.read_text(encoding="ascii").strip())
        if len(raw) == 32:
            return raw
    new_key = os.urandom(32)
    fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, base64.b64encode(new_key))
    finally:
        os.close(fd)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return new_key


def dpapi_encrypt(plaintext: str) -> str:
    """Encrypt UTF-8 string using current OS user's local secret store (DPAPI on Windows, Keychain/keyfile+AES-GCM on Unix)."""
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
    """Decrypt local OS-bound secret blob back to UTF-8 string."""
    if not ciphertext_b64:
        return ""

    if ciphertext_b64.startswith(_LOCAL_GCM_PREFIX):
        blob = base64.b64decode(ciphertext_b64[len(_LOCAL_GCM_PREFIX):])
        nonce, ct = blob[:12], blob[12:]
        key = _get_or_create_unix_master_key()
        return AESGCM(key).decrypt(nonce, ct, _LOCAL_GCM_AAD).decode("utf-8")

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
        decrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return decrypted.decode("utf-8")
    finally:
        _kernel32.LocalFree(out_blob.pbData)


# ── Portable AES-256-GCM Backup (for syncing vault between PCs) ─────────────

def _derive_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=310_000,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_portable_bundle(payload: dict[str, Any], passphrase: str) -> dict[str, Any]:
    """Encrypt a JSON-serializable dict with a user passphrase (AES-256-GCM)."""
    if len(passphrase) < 6:
        raise ValueError("导出密码至少需要 6 位字符")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    aes = AESGCM(key)
    plaintext = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    ct = aes.encrypt(nonce, plaintext, b"GoogleAccountHub::Portable::v1")
    return {
        "format": "google-account-hub-vault",
        "version": 1,
        "kdf": "pbkdf2-sha256-310000",
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ct).decode("ascii"),
    }


def decrypt_portable_bundle(bundle: dict[str, Any], passphrase: str) -> dict[str, Any]:
    """Decrypt a portable .ghub vault bundle."""
    if bundle.get("format") != "google-account-hub-vault":
        raise ValueError("无效的备份文件格式")
    salt = base64.b64decode(bundle["salt"])
    nonce = base64.b64decode(bundle["nonce"])
    ct = base64.b64decode(bundle["ciphertext"])
    key = _derive_key(passphrase, salt)
    aes = AESGCM(key)
    try:
        plaintext = aes.decrypt(nonce, ct, b"GoogleAccountHub::Portable::v1")
    except Exception as exc:
        raise ValueError("解密失败：密码错误或文件已损坏") from exc
    return json.loads(plaintext.decode("utf-8"))


# ── Cross-Platform Clipboard with Auto-Clear ────────────────────────────────

_clip_lock = threading.Lock()
_clip_timer: threading.Timer | None = None
_last_copied_text: str | None = None

if _IS_WIN:
    _CF_UNICODETEXT = 13
    _GMEM_MOVEABLE = 0x0002
    _kernel32.GlobalAlloc.argtypes = [ctypes.wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = ctypes.wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = [ctypes.wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [ctypes.wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = ctypes.wintypes.BOOL
    _user32.OpenClipboard.argtypes = [ctypes.wintypes.HWND]
    _user32.OpenClipboard.restype = ctypes.wintypes.BOOL
    _user32.SetClipboardData.argtypes = [ctypes.wintypes.UINT, ctypes.wintypes.HANDLE]
    _user32.SetClipboardData.restype = ctypes.wintypes.HANDLE
    _user32.GetClipboardData.argtypes = [ctypes.wintypes.UINT]
    _user32.GetClipboardData.restype = ctypes.wintypes.HANDLE


def _set_clipboard_raw(text: str) -> None:
    if _IS_WIN:
        data = (text + "\0").encode("utf-16-le")
        h_mem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
        if not h_mem:
            raise RuntimeError("GlobalAlloc failed")
        ptr = _kernel32.GlobalLock(h_mem)
        if not ptr:
            raise RuntimeError("GlobalLock failed")
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            _kernel32.GlobalUnlock(h_mem)

        if not _user32.OpenClipboard(None):
            raise RuntimeError("无法打开系统剪贴板")
        try:
            _user32.EmptyClipboard()
            _user32.SetClipboardData(_CF_UNICODETEXT, h_mem)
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
    except Exception:
        pass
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
    except Exception:
        pass


def copy_secret_to_clipboard(text: str, clear_after_seconds: int = 30) -> None:
    """Copy a secret to the OS clipboard and auto-clear if unchanged after N seconds."""
    global _clip_timer, _last_copied_text
    with _clip_lock:
        if _clip_timer is not None:
            _clip_timer.cancel()
            _clip_timer = None
        _set_clipboard_raw(text)
        _last_copied_text = text

        if clear_after_seconds > 0:
            def _clear_if_unchanged(expected: str) -> None:
                with _clip_lock:
                    try:
                        current = _get_clipboard_raw()
                        if current == expected:
                            _clear_clipboard_raw()
                    except Exception:
                        pass

            _clip_timer = threading.Timer(clear_after_seconds, _clear_if_unchanged, args=(text,))
            _clip_timer.daemon = True
            _clip_timer.start()
