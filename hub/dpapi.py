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
import time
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

    # Private WinDLL instances so argtypes/restype declared here never leak into other modules
    # (pywebview / pystray share the global ``ctypes.windll`` loader cache).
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


def _linux_keyfile_path() -> Path:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "google-account-hub"
    cfg.mkdir(parents=True, exist_ok=True)
    return cfg / ".master.key"


_MAC_KEYCHAIN_SERVICE = "GoogleAccountHub"
_MAC_KEYCHAIN_ACCOUNT = "master_key"
_MAC_ITEM_NOT_FOUND = 44  # `security` exit code for errSecItemNotFound
_unix_key_lock = threading.Lock()
_unix_key_cache: bytes | None = None


def _decode_master_key(raw_b64: str, source: str) -> bytes:
    try:
        key = base64.b64decode(raw_b64.strip(), validate=True)
    except Exception as exc:
        raise RuntimeError(f"本地主密钥已损坏（{source}），已停止以免覆盖。请从备份恢复后重试。") from exc
    if len(key) != 32:
        raise RuntimeError(f"本地主密钥长度异常（{source}），已停止以免覆盖。请从备份恢复后重试。")
    return key


def _read_unix_keyfile(key_path: Path) -> bytes | None:
    """Return the keyfile master key, None if it does not exist; raise if it exists but is unreadable/corrupt."""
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
        # Another process created it concurrently: use theirs, never overwrite.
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
        pass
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
            # Locked keychain / denied prompt / timeout: refuse instead of silently generating a new key.
            raise RuntimeError(f"无法读取 macOS 钥匙串中的主密钥: {exc}") from exc
        if res.returncode == 0:
            return _decode_master_key(res.stdout, "macOS 钥匙串")
        if res.returncode != _MAC_ITEM_NOT_FOUND:
            raise RuntimeError(
                f"无法读取 macOS 钥匙串中的主密钥（exit {res.returncode}），请解锁钥匙串或允许访问后重试"
            )
        # Not in keychain: an older run may have fallen back to the keyfile; keep using it.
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
        except Exception:
            pass
        # Keychain unavailable for writing: fall back to a 0600 keyfile below.

    existing = _read_unix_keyfile(key_path)
    if existing is not None:
        return existing
    return _create_unix_keyfile(key_path)


def _get_or_create_unix_master_key() -> bytes:
    """Retrieve or generate a 32-byte local master key (macOS Keychain or Linux 0600 keyfile).

    Never silently replaces an existing-but-unreadable key: that would make every stored secret
    undecryptable. Errors are raised instead so the user can unlock / restore.
    """
    global _unix_key_cache
    with _unix_key_lock:
        if _unix_key_cache is None:
            _unix_key_cache = _load_or_create_unix_master_key()
        return _unix_key_cache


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

    # Formats that tell Windows clipboard history (Win+V), cloud clipboard sync and clipboard
    # monitors to skip this content. See "Cloud Clipboard and Clipboard History Formats" (MSDN).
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
        """Place ``data`` on the (already opened) clipboard. Frees the memory if Windows rejects it."""
        h_mem = _alloc_global(data)
        if not _user32.SetClipboardData(fmt, h_mem):
            _kernel32.GlobalFree(h_mem)
            return False
        return True  # ownership transferred to the system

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
