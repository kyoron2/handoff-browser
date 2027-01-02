"""系统模块 Pydantic Schema：设置默认项、数据目录、备份同步与路由规则。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


DEFAULT_SETTINGS: dict[str, str] = {
    "flclash_host": "",
    "flclash_port": "",
    "default_browser": "edge",
    "clipboard_clear_sec": "30",
    "max_active_windows": "0",
    "global_ai_paused": "0",
    "router_fallback_browser": "edge",
    "router_patterns": "accounts.google.com/o/oauth2\naccounts.google.com/v3/signin\naccounts.google.com/ServiceLogin",
    "sync_folder": "",
    "sync_auto": "0",
    "sync_passphrase_enc": "",
    "sync_last_at": "0",
}

# 绑定本机 OS 用户的设置项：严禁导出进便携备份或被跨机导入覆盖。
MACHINE_BOUND_SETTINGS = frozenset({"sync_passphrase_enc", "sync_folder", "sync_last_at"})

# 仅允许通过专用内部流程写入的设置项（禁止通用 /api/settings 接口直接篡改）。
INTERNAL_SETTINGS = frozenset({"sync_passphrase_enc", "sync_last_at"})


def _parse_int_setting(key: str, value: Any, minimum: int, maximum: int | None = None) -> str:
    raw = str(value if value is not None else "").strip()
    if raw == "":
        return DEFAULT_SETTINGS.get(key, "0")
    try:
        num = int(raw)
    except ValueError as exc:
        raise ValueError(f"设置项 {key} 必须是整数") from exc
    if num < minimum or (maximum is not None and num > maximum):
        bound = f"{minimum}-{maximum}" if maximum is not None else f">= {minimum}"
        raise ValueError(f"设置项 {key} 超出允许范围（{bound}）")
    return str(num)


def normalize_setting_value(key: str, value: Any) -> str:
    """校验并规范化单个系统设置值。"""
    if key == "flclash_port":
        return _parse_int_setting(key, value, 1, 65535)
    if key == "clipboard_clear_sec":
        return _parse_int_setting(key, value, 0)
    if key == "max_active_windows":
        return _parse_int_setting(key, value, 0)
    if key == "global_ai_paused":
        return "1" if str(value).strip().lower() in ("1", "true", "yes", "on") else "0"
    return str(value if value is not None else "").strip()


class DataDirUpdateSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data_dir: str = ""
    migrate: bool = False


class DataDirImportLegacySchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source_dir: str


class VaultExportSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    passphrase: str


class VaultImportSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bundle: dict[str, Any]
    passphrase: str
    mode: str = "merge"


class SyncConfigSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    folder: str = ""
    sync_folder: str = ""
    passphrase: str = ""
    auto: bool | None = None
    sync_auto: bool | None = None

    def resolved_folder(self) -> str:
        return (self.folder or self.sync_folder or "").strip()

    def resolved_auto(self) -> bool:
        if self.auto is not None:
            return bool(self.auto)
        if self.sync_auto is not None:
            return bool(self.sync_auto)
        return False


class SyncActionSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    folder: str = ""
    sync_folder: str = ""
    passphrase: str = ""

    def resolved_folder(self) -> str:
        return (self.folder or self.sync_folder or "").strip()


class ClipboardSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = ""
    secret: bool = True
    clear_after_seconds: int | None = None


class AutostartSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False


class McpInstallSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    client: str
