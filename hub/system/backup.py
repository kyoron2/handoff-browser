"""全库加密备份（.ghub）与云盘目录自动同步服务。

位于单向依赖顶层，统一聚合 accounts + ai(playbooks) + system(settings)：
- 导出包含稳定 account.id、ai_* 护栏、quick_urls、proxy_profiles、workspace_sets 与 playbooks；
- 导入兼容旧版 v1 .ghub（缺失 account.id 时按 email/label 建立 old_id->new_id 映射重绑剧本）；
- 严禁静默吞错：所有解析/导入异常均汇总返回或抛明确业务错误。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from hub.accounts.service import AccountService
from hub.ai.playbook_service import PlaybookService
from hub.core.crypto import (
    decrypt_portable_bundle,
    dpapi_decrypt,
    dpapi_encrypt,
    encrypt_portable_bundle,
)
from hub.core.database import Database
from hub.core.errors import ValidationError
from hub.system.models import Setting
from hub.system.schemas import DEFAULT_SETTINGS, MACHINE_BOUND_SETTINGS

SYNC_FILENAME = "handoff_vault_sync.ghub"


class BackupService:
    """管理便携加密备份导出/导入及共享目录自动同步。"""

    def __init__(self, db: Database, accounts: AccountService, playbooks: PlaybookService) -> None:
        self.db = db
        self.accounts = accounts
        self.playbooks = playbooks

    def _get_settings_raw(self) -> dict[str, str]:
        with self.db.session() as sess:
            rows = sess.query(Setting).all()
            out = dict(DEFAULT_SETTINGS)
            for r in rows:
                out[r.key] = r.value
            return out

    def _set_setting(self, key: str, value: str) -> None:
        with self.db.session() as sess:
            row = sess.get(Setting, key)
            if row is None:
                sess.add(Setting(key=key, value=value))
            else:
                row.value = value

    def export_portable(self, passphrase: str) -> dict[str, Any]:
        """将全部业务表（账号含凭据与稳定 ID、代理预设、情景组、设置、Playbooks）加密导出为 .ghub。"""
        raw_accounts = []
        for acc in self.accounts.list_accounts():
            internal = self.accounts.get_account_internal(acc["id"]) or {}
            secrets = self.accounts.get_account_secrets(acc["id"])
            raw_accounts.append(
                {
                    "id": acc["id"],
                    "label": acc["label"],
                    "email": acc["email"],
                    "tier": acc["tier"],
                    "browser": acc["browser"],
                    "proxy_url": internal.get("_raw_proxy_url", ""),
                    "proxy_profile_id": acc["proxy_profile_id"],
                    "app_url": acc["app_url"],
                    "color": acc["color"],
                    "notes": acc["notes"],
                    "pinned": acc["pinned"],
                    "tags": acc["tags"],
                    "ai_readonly": acc["ai_readonly"],
                    "ai_paused": acc["ai_paused"],
                    "ai_allowed_domains": acc["ai_allowed_domains"],
                    "quick_urls": acc["quick_urls"],
                    **secrets,
                }
            )
        settings = {
            k: v for k, v in self._get_settings_raw().items() if k not in MACHINE_BOUND_SETTINGS
        }
        payload = {
            "exported_at": time.time(),
            "accounts": raw_accounts,
            "proxy_profiles": self.accounts.list_proxy_profiles(include_raw_url=True),
            "workspace_sets": self.accounts.list_workspace_sets(),
            "playbooks": self.playbooks.list_all(),
            "settings": settings,
        }
        try:
            return encrypt_portable_bundle(payload, passphrase)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    def import_portable(self, bundle: dict[str, Any], passphrase: str, mode: str = "merge") -> dict[str, Any]:
        """解密并导入 .ghub 备份包（兼容缺失 ID 的旧 v1 包并自动重绑账号级 Playbook）。"""
        try:
            payload = decrypt_portable_bundle(bundle, passphrase)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        if not isinstance(payload, dict):
            raise ValidationError("备份内容结构异常")

        if mode == "replace":
            for acc in self.accounts.list_accounts():
                self.accounts.delete_account(acc["id"])

        imported_profiles = 0
        for prof in payload.get("proxy_profiles") or []:
            if isinstance(prof, dict) and prof.get("name") and prof.get("proxy_url"):
                self.accounts.save_proxy_profile(prof)
                imported_profiles += 1

        existing_by_key = {
            (a["email"].lower(), a["label"].lower()): a["id"] for a in self.accounts.list_accounts()
        }
        existing_ids = {a["id"] for a in self.accounts.list_accounts()}
        old_to_new_id: dict[str, str] = {}
        imported_accounts = 0
        created_accounts = 0
        updated_accounts = 0

        for item in payload.get("accounts") or []:
            if not isinstance(item, dict):
                continue
            old_id = str(item.get("id") or "").strip()
            key = (str(item.get("email") or "").lower(), str(item.get("label") or "").lower())
            if mode == "merge" and old_id and old_id in existing_ids:
                old_to_new_id[old_id] = old_id
                self.accounts.update_account(old_id, item)
                imported_accounts += 1
                updated_accounts += 1
                continue
            if mode == "merge" and key in existing_by_key and not old_id:
                mapped = existing_by_key[key]
                self.accounts.update_account(mapped, item)
                imported_accounts += 1
                updated_accounts += 1
                continue
            create_data = dict(item)
            if old_id and old_id in existing_ids:
                create_data.pop("id", None)
            created = self.accounts.create_account(create_data)
            if old_id:
                old_to_new_id[old_id] = created["id"]
            existing_ids.add(created["id"])
            imported_accounts += 1
            created_accounts += 1

        imported_sets = 0
        for ws in payload.get("workspace_sets") or []:
            if isinstance(ws, dict) and ws.get("name"):
                ws_copy = dict(ws)
                ws_copy["account_ids"] = [
                    old_to_new_id.get(str(aid), str(aid)) for aid in (ws.get("account_ids") or [])
                ]
                self.accounts.save_workspace_set(ws_copy)
                imported_sets += 1

        imported_playbooks = 0
        playbook_errors: list[str] = []
        for pb in payload.get("playbooks") or []:
            if not isinstance(pb, dict) or not pb.get("name") or not pb.get("content"):
                continue
            pb_acc_ids = pb.get("account_ids") if isinstance(pb.get("account_ids"), list) else []
            raw_acc_id = str(pb.get("account_id") or (pb_acc_ids[0] if pb_acc_ids else "")).strip()
            mapped_acc_id = old_to_new_id.get(raw_acc_id, raw_acc_id)
            try:
                self.playbooks.save(
                    name=str(pb["name"]),
                    description=str(pb.get("description") or ""),
                    content=str(pb["content"]),
                    account_id=mapped_acc_id,
                    site=str(pb.get("site") or "general"),
                    scope=str(pb.get("scope") or "account"),
                    source=str(pb.get("source") or "user"),
                    slug=str(pb.get("slug") or "") or None,
                    status=str(pb.get("status") or "verified"),
                )
                imported_playbooks += 1
            except Exception as exc:
                playbook_errors.append(f"{pb.get('name')}: {exc}")

        for k, v in (payload.get("settings") or {}).items():
            if k in DEFAULT_SETTINGS and k not in MACHINE_BOUND_SETTINGS:
                self._set_setting(k, str(v))

        return {
            "ok": True,
            "accounts": imported_accounts,
            "imported": created_accounts,
            "updated": updated_accounts,
            "proxy_profiles": imported_profiles,
            "workspace_sets": imported_sets,
            "playbooks": imported_playbooks,
            "playbook_errors": playbook_errors,
        }

    # ── 云盘目录自动同步 ────────────────────────────────────────────────────

    def get_sync_status(self) -> dict[str, Any]:
        s = self._get_settings_raw()
        folder = s.get("sync_folder", "").strip()
        has_pw = bool(s.get("sync_passphrase_enc", ""))
        return {
            "configured": bool(folder and has_pw),
            "has_passphrase": has_pw,
            "folder": folder,
            "auto": s.get("sync_auto") == "1",
            "last_at": float(s.get("sync_last_at") or 0),
        }

    def configure_sync(self, *, folder: str, passphrase: str, auto: bool) -> dict[str, Any]:
        clean_folder = (folder or "").strip()
        if clean_folder:
            Path(clean_folder).mkdir(parents=True, exist_ok=True)
            self._set_setting("sync_folder", clean_folder)
        if passphrase:
            if len(passphrase) < 6:
                raise ValidationError("同步密码至少需要 6 位字符")
            self._set_setting("sync_passphrase_enc", dpapi_encrypt(passphrase))
        self._set_setting("sync_auto", "1" if auto else "0")
        return self.get_sync_status()

    def _resolve_sync_params(self, folder: str = "", passphrase: str = "") -> tuple[Path, str]:
        s = self._get_settings_raw()
        target_dir = (folder or s.get("sync_folder") or "").strip()
        if not target_dir:
            raise ValidationError("尚未配置同步目录")
        pw = passphrase or (dpapi_decrypt(s["sync_passphrase_enc"]) if s.get("sync_passphrase_enc") else "")
        if len(pw) < 6:
            raise ValidationError("尚未配置有效的同步密码")
        return Path(target_dir), pw

    def sync_push(self, folder: str = "", passphrase: str = "") -> dict[str, Any]:
        target_dir, pw = self._resolve_sync_params(folder, passphrase)
        target_dir.mkdir(parents=True, exist_ok=True)
        accounts_count = len(self.accounts.list_accounts())
        bundle = self.export_portable(pw)
        dest = target_dir / SYNC_FILENAME
        tmp = dest.with_suffix(".ghub.tmp")
        tmp.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, dest)
        now = time.time()
        self._set_setting("sync_last_at", str(now))
        return {"ok": True, "path": str(dest), "accounts_count": accounts_count, "last_at": now}

    def sync_pull(self, folder: str = "", passphrase: str = "") -> dict[str, Any]:
        target_dir, pw = self._resolve_sync_params(folder, passphrase)
        src = target_dir / SYNC_FILENAME
        if not src.is_file():
            raise ValidationError(f"同步目录中未找到备份文件：{src}")
        bundle = json.loads(src.read_text(encoding="utf-8"))
        res = self.import_portable(bundle, pw, mode="merge")
        now = time.time()
        self._set_setting("sync_last_at", str(now))
        return {**res, "last_at": now}
