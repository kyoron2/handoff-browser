"""一键为主流 AI 客户端写入 Handoff 统一 MCP 服务配置（零额外 Skill 依赖）。

- 打包环境指向伴生控制台程序 ``handoff-mcp.exe``（无参数）；
- 源码环境指向 ``.venv/python -m hub.mcp``。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any


def resolve_mcp_launch_spec(
    command_override: str | None = None,
    *,
    frozen: bool | None = None,
    executable: str | None = None,
) -> tuple[str, list[str]]:
    """返回 (command, args) 用于写入各 AI 客户端的 MCP 配置。"""
    if command_override and command_override.strip():
        return command_override.strip(), []
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    exe_path = Path(executable if executable is not None else sys.executable).resolve()
    if is_frozen:
        if os.name == "nt":
            mcp_sibling = exe_path.parent / "handoff-mcp.exe"
            if mcp_sibling.is_file():
                return str(mcp_sibling), []
        return str(exe_path), []
    return str(exe_path), ["-m", "hub.mcp"]


def _quote_cmd(cmd: str) -> str:
    return f'"{cmd}"' if (" " in cmd and not (cmd.startswith('"') and cmd.endswith('"'))) else cmd


def build_unified_mcp_snippets(command_override: str | None = None, tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """生成主流 AI 客户端的即拷即用统一 MCP 配置片段与 Skill 安装信息。"""
    cmd, args = resolve_mcp_launch_spec(command_override)
    full_cmd = " ".join([_quote_cmd(cmd), *args])

    mcp_entry = {"mcpServers": {"handoff": {"command": cmd, "args": args}}}
    json_config = json.dumps(mcp_entry, indent=2, ensure_ascii=False)
    opencode_config = json.dumps(
        {"$schema": "https://opencode.ai/config.json", "mcp": {"handoff": {"type": "local", "command": [cmd, *args], "enabled": True}}},
        indent=2,
        ensure_ascii=False,
    )
    vscode_config = json.dumps(
        {"servers": {"handoff": {"type": "stdio", "command": cmd, "args": args}}},
        indent=2,
        ensure_ascii=False,
    )
    toml_cmd = cmd.replace("\\", "\\\\").replace('"', '\\"')
    toml_args = json.dumps(args, ensure_ascii=False)
    codex_toml = (
        f"# ~/.codex/config.toml\n[mcp_servers.handoff]\n"
        f'command = "{toml_cmd}"\nargs = {toml_args}\n\n'
        f"# 或直接执行:\n# codex mcp add handoff -- {full_cmd}"
    )

    return {
        "server_name": "handoff",
        "command": cmd,
        "args": args,
        "tools": tools or [],
        "claude_code": f"claude mcp add handoff -- {full_cmd}",
        "cursor_json": json_config,
        "antigravity_json": json_config,
        "codex_toml": codex_toml,
        "opencode_json": opencode_config,
        "gemini_cli_json": json_config,
        "vscode_json": vscode_config,
        "trae_json": json_config,
        "cline_json": json_config,
        "generic_json": json_config,
        "auto_install_clients": [
            "claude_code",
            "cursor_json",
            "antigravity_json",
            "codex_toml",
            "opencode_json",
            "gemini_cli_json",
            "vscode_json",
            "trae_json",
            "cline_json",
        ],
    }


def _mcp_client_config_path(client: str, home_dir: Path | None = None, appdata_dir: Path | None = None) -> tuple[Path, str]:
    home = (home_dir if home_dir is not None else Path.home()).resolve()
    if appdata_dir is not None:
        appdata = appdata_dir.resolve()
    elif os.name == "nt" and os.environ.get("APPDATA", "").strip():
        appdata = Path(os.environ["APPDATA"]).resolve()
    else:
        appdata = home / ".config"

    agy_cfg_dir = home / ".gemini" / "config"
    agy_path = (
        agy_cfg_dir / "mcp_config.json"
        if (agy_cfg_dir.is_dir() or (agy_cfg_dir / "mcp_config.json").is_file())
        else (home / ".gemini" / "antigravity" / "mcp_config.json")
    )
    mapping: dict[str, tuple[Path, str]] = {
        "claude_code": (home / ".claude.json", "mcpServers"),
        "cursor_json": (home / ".cursor" / "mcp.json", "mcpServers"),
        "antigravity_json": (agy_path, "mcpServers"),
        "codex_toml": (home / ".codex" / "config.toml", "codex_toml"),
        "opencode_json": (home / ".config" / "opencode" / "opencode.json", "opencode"),
        "gemini_cli_json": (home / ".gemini" / "settings.json", "mcpServers"),
        "vscode_json": (appdata / "Code" / "User" / "mcp.json", "vscode"),
        "trae_json": (appdata / "Trae" / "User" / "mcp.json", "mcpServers"),
        "cline_json": (appdata / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "settings" / "cline_mcp_settings.json", "mcpServers"),
    }
    if client not in mapping:
        raise ValueError(f"暂不支持自动写入客户端 '{client}'，请复制配置片段手动粘贴。")
    return mapping[client]


def _write_mcp_config_at_path(
    target_path: Path,
    kind: str,
    cmd: str,
    args: list[str],
) -> str:
    """非破坏性合并写入单个 MCP 配置文件，返回备份路径（如有）。"""
    backup_path = ""
    if kind == "codex_toml":
        import tomllib

        raw = ""
        if target_path.is_file():
            raw = target_path.read_text(encoding="utf-8-sig")
            if raw.strip():
                tomllib.loads(raw)
            bak = target_path.with_name(f"{target_path.name}.handoff.bak")
            shutil.copy2(target_path, bak)
            backup_path = str(bak)
        toml_cmd = cmd.replace("\\", "\\\\").replace('"', '\\"')
        toml_args = json.dumps(args, ensure_ascii=False)
        block = f'[mcp_servers.handoff]\ncommand = "{toml_cmd}"\nargs = {toml_args}\n'
        sec_re = re.compile(r"(?ms)^\[mcp_servers\.handoff\]\s*\r?\n.*?(?=^\[|\Z)")
        new_raw = sec_re.sub(lambda _m: block + "\n", raw, count=1) if sec_re.search(raw) else ((raw.rstrip() + "\n\n" + block) if raw.strip() else block)
        tomllib.loads(new_raw)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = target_path.with_suffix(target_path.suffix + ".tmp")
        tmp.write_text(new_raw, encoding="utf-8")
        os.replace(tmp, target_path)
    else:
        existing: dict[str, Any] = {}
        if target_path.is_file():
            raw = target_path.read_text(encoding="utf-8-sig")
            if raw.strip():
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise ValueError(f"目标配置文件不是合法 JSON 对象：{target_path}")
                existing = parsed
            bak = target_path.with_name(f"{target_path.name}.handoff.bak")
            shutil.copy2(target_path, bak)
            backup_path = str(bak)
        if kind == "opencode":
            existing.setdefault("$schema", "https://opencode.ai/config.json")
            mcp_map = existing.setdefault("mcp", {})
            if isinstance(mcp_map, dict):
                mcp_map["handoff"] = {"type": "local", "command": [cmd, *args], "enabled": True}
        elif kind == "vscode":
            srv_map = existing.setdefault("servers", {})
            if isinstance(srv_map, dict):
                srv_map["handoff"] = {"type": "stdio", "command": cmd, "args": args}
        else:
            srv_map = existing.setdefault("mcpServers", {})
            if isinstance(srv_map, dict):
                srv_map["handoff"] = {"command": cmd, "args": args}
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = target_path.with_suffix(target_path.suffix + ".tmp")
        tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target_path)
    return backup_path


def install_mcp_config_for_client(
    client: str,
    command_override: str | None = None,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
) -> dict[str, Any]:
    """非破坏性合并写入 Handoff MCP 配置（自动备份 .handoff.bak）。"""
    target_path, kind = _mcp_client_config_path(client, home_dir=home_dir, appdata_dir=appdata_dir)
    cmd, args = resolve_mcp_launch_spec(command_override)
    backup_path = _write_mcp_config_at_path(target_path, kind, cmd, args)

    removed_skills = cleanup_legacy_v1_skills(home_dir=home_dir)
    msg = f"已写入 {target_path}" + ("（已自动备份原文件）" if backup_path else "")
    if removed_skills:
        msg += f"，并已清理 {len(removed_skills)} 个旧版 Skill 目录"
    return {
        "ok": True,
        "client": client,
        "path": str(target_path),
        "backup_path": backup_path,
        "command": cmd,
        "args": args,
        "removed_legacy_skills": removed_skills,
        "message": msg,
    }


def _legacy_skill_dirs(home_dir: Path | None = None) -> list[Path]:
    home = (home_dir if home_dir is not None else Path.home()).resolve()
    return [
        home / ".agents" / "skills" / "handoff",
        home / ".claude" / "skills" / "handoff",
        home / ".cursor" / "skills" / "handoff",
        home / ".gemini" / "skills" / "handoff",
        home / ".gemini" / "config" / "skills" / "handoff",
        home / ".gemini" / "antigravity" / "skills" / "handoff",
    ]


def cleanup_legacy_v1_skills(home_dir: Path | None = None) -> list[str]:
    """清理 v1.x 残留的本地 Handoff Skill 目录（仅在确认含 SKILL.md 时删除）。"""
    removed: list[str] = []
    for dest in _legacy_skill_dirs(home_dir=home_dir):
        try:
            if dest.is_dir() and (dest / "SKILL.md").is_file():
                shutil.rmtree(dest)
                removed.append(str(dest))
        except OSError:
            continue
    return removed


def _entry_uses_legacy_cli(command: Any, args: Any) -> bool:
    parts: list[str] = []
    if isinstance(command, str):
        parts.append(command)
    elif isinstance(command, list):
        parts.extend(str(x) for x in command)
    if isinstance(args, list):
        parts.extend(str(x) for x in args)
    joined = " ".join(parts).lower()
    return "handoff-cli" in joined or "mcp-server" in joined


def _client_config_has_legacy_cli(target_path: Path, kind: str) -> bool:
    if not target_path.is_file():
        return False
    try:
        raw = target_path.read_text(encoding="utf-8-sig")
    except OSError:
        return False
    if not raw.strip():
        return False
    if kind == "codex_toml":
        import tomllib

        try:
            parsed = tomllib.loads(raw)
        except Exception:
            return False
        srv = (parsed.get("mcp_servers") or {}).get("handoff")
        if not isinstance(srv, dict):
            return False
        return _entry_uses_legacy_cli(srv.get("command"), srv.get("args"))
    try:
        parsed = json.loads(raw)
    except Exception:
        return False
    if not isinstance(parsed, dict):
        return False
    if kind == "opencode":
        srv = (parsed.get("mcp") or {}).get("handoff")
    elif kind == "vscode":
        srv = (parsed.get("servers") or {}).get("handoff")
    else:
        srv = (parsed.get("mcpServers") or {}).get("handoff")
    if not isinstance(srv, dict):
        return False
    return _entry_uses_legacy_cli(srv.get("command"), srv.get("args"))


def cleanup_legacy_v1_app_dir(app_dir: Path | None = None) -> list[str]:
    """清理打包目录中 v1.x 残留的 handoff-cli.exe 与 skills 目录（便携版覆盖解压同样生效）。"""
    if app_dir is None:
        if not getattr(sys, "frozen", False):
            return []
        app_dir = Path(sys.executable).resolve().parent
    else:
        app_dir = app_dir.resolve()
    # 安全守卫：仅当同目录已存在 v2 的 handoff-mcp.exe（或 handoff-mcp）时执行，避免误删源码目录。
    if not ((app_dir / "handoff-mcp.exe").is_file() or (app_dir / "handoff-mcp").is_file()):
        return []
    removed: list[str] = []
    legacy_cli = app_dir / "handoff-cli.exe"
    if legacy_cli.is_file():
        try:
            legacy_cli.unlink()
            removed.append(str(legacy_cli))
        except OSError:
            pass
    legacy_skills = app_dir / "skills"
    if legacy_skills.is_dir() and (legacy_skills / "handoff" / "SKILL.md").is_file():
        try:
            shutil.rmtree(legacy_skills)
            removed.append(str(legacy_skills))
        except OSError:
            pass
    return removed


def cleanup_legacy_v1_artifacts(
    command_override: str | None = None,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
    app_dir: Path | None = None,
) -> dict[str, Any]:
    """幂等清理 v1.x 残留的程序目录旧文件与 Skill 目录，并将仍指向 handoff-cli/mcp-server 的客户端配置迁移至 handoff-mcp。"""
    removed_app_files = cleanup_legacy_v1_app_dir(app_dir=app_dir)
    removed_skills = cleanup_legacy_v1_skills(home_dir=home_dir)
    migrated_clients: list[str] = []
    cmd, args = resolve_mcp_launch_spec(command_override)
    all_clients = (
        "claude_code",
        "cursor_json",
        "antigravity_json",
        "codex_toml",
        "opencode_json",
        "gemini_cli_json",
        "vscode_json",
        "trae_json",
        "cline_json",
    )
    checked_paths: set[Path] = set()
    for client in all_clients:
        try:
            target_path, kind = _mcp_client_config_path(client, home_dir=home_dir, appdata_dir=appdata_dir)
            checked_paths.add(target_path.resolve())
            if _client_config_has_legacy_cli(target_path, kind):
                _write_mcp_config_at_path(target_path, kind, cmd, args)
                migrated_clients.append(client)
        except Exception:
            continue
    # Antigravity 在部分机器同时存在 .gemini/config 与 .gemini/antigravity 两套配置路径，需一并巡检迁移。
    home = (home_dir if home_dir is not None else Path.home()).resolve()
    for extra_path in (
        home / ".gemini" / "config" / "mcp_config.json",
        home / ".gemini" / "antigravity" / "mcp_config.json",
    ):
        try:
            resolved = extra_path.resolve()
            if resolved in checked_paths:
                continue
            checked_paths.add(resolved)
            if _client_config_has_legacy_cli(extra_path, "mcpServers"):
                _write_mcp_config_at_path(extra_path, "mcpServers", cmd, args)
                if "antigravity_json" not in migrated_clients:
                    migrated_clients.append("antigravity_json")
        except Exception:
            continue
    return {
        "ok": True,
        "removed_app_files": removed_app_files,
        "removed_skills": removed_skills,
        "migrated_clients": migrated_clients,
    }
