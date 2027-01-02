"""一键为主流 AI 客户端写入 Handoff 统一 MCP 服务配置（零额外 Skill 依赖）。

- 打包环境指向伴生控制台程序 ``handoff-mcp.exe``（无参数）；
- 源码或 PyPI 环境支持默认 ``python -m hub.mcp``，或通过 ``command_override`` + ``args_override`` 定制启动命令。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

SUPPORTED_CLIENTS: tuple[str, ...] = (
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

_PRIMARY_ALIAS: dict[str, str] = {
    "claude_code": "claude",
    "cursor_json": "cursor",
    "antigravity_json": "antigravity",
    "codex_toml": "codex",
    "opencode_json": "opencode",
    "gemini_cli_json": "gemini",
    "vscode_json": "vscode",
    "trae_json": "trae",
    "cline_json": "cline",
}

CLIENT_ALIASES: dict[str, str] = {
    # Short aliases
    "claude": "claude_code",
    "claude-code": "claude_code",
    "cursor": "cursor_json",
    "antigravity": "antigravity_json",
    "agy": "antigravity_json",
    "codex": "codex_toml",
    "opencode": "opencode_json",
    "gemini": "gemini_cli_json",
    "gemini-cli": "gemini_cli_json",
    "vscode": "vscode_json",
    "trae": "trae_json",
    "cline": "cline_json",
    # Canonical keys
    "claude_code": "claude_code",
    "cursor_json": "cursor_json",
    "antigravity_json": "antigravity_json",
    "codex_toml": "codex_toml",
    "opencode_json": "opencode_json",
    "gemini_cli_json": "gemini_cli_json",
    "vscode_json": "vscode_json",
    "trae_json": "trae_json",
    "cline_json": "cline_json",
}


def resolve_client_key(name: str) -> str:
    """将客户端简称或规范键解析为规范客户端键；未知名称抛出 ValueError。"""
    key = str(name or "").strip().lower()
    if key in CLIENT_ALIASES:
        return CLIENT_ALIASES[key]
    supported_aliases = ", ".join(_PRIMARY_ALIAS[c] for c in SUPPORTED_CLIENTS)
    supported_canonical = ", ".join(SUPPORTED_CLIENTS)
    raise ValueError(
        f"暂不支持自动写入客户端 '{name}'。支持的客户端：{supported_aliases}（规范键：{supported_canonical}）。"
    )


def resolve_mcp_launch_spec(
    command_override: str | None = None,
    *,
    args_override: list[str] | None = None,
    frozen: bool | None = None,
    executable: str | None = None,
) -> tuple[str, list[str]]:
    """返回 (command, args) 用于写入各 AI 客户端的 MCP 配置。"""
    if command_override and command_override.strip():
        return command_override.strip(), [str(a) for a in (args_override or [])]
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    exe_path = Path(executable if executable is not None else sys.executable).resolve()
    if is_frozen:
        sibling_names = ("handoff-mcp.exe", "handoff-mcp") if os.name == "nt" else ("handoff-mcp",)
        for name in sibling_names:
            mcp_sibling = exe_path.parent / name
            if mcp_sibling.is_file():
                return str(mcp_sibling), []
        stem = exe_path.stem.lower()
        if stem == "handoff-mcp":
            return str(exe_path), []
        return str(exe_path), ["mcp"]
    return str(exe_path), ["-m", "hub.mcp"]


def _quote_cmd(cmd: str) -> str:
    return f'"{cmd}"' if (" " in cmd and not (cmd.startswith('"') and cmd.endswith('"'))) else cmd


def build_unified_mcp_snippets(
    command_override: str | None = None,
    tools: list[dict[str, Any]] | None = None,
    *,
    args_override: list[str] | None = None,
) -> dict[str, Any]:
    """生成主流 AI 客户端的即拷即用统一 MCP 配置片段与 Skill 安装信息。"""
    cmd, args = resolve_mcp_launch_spec(command_override, args_override=args_override)
    full_cmd = " ".join([_quote_cmd(cmd), *(_quote_cmd(a) for a in args)])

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
        "auto_install_clients": list(SUPPORTED_CLIENTS),
    }


def _mcp_client_config_path(client: str, home_dir: Path | None = None, appdata_dir: Path | None = None) -> tuple[Path, str]:
    canonical = resolve_client_key(client)
    home = (home_dir if home_dir is not None else Path.home()).resolve()
    if appdata_dir is not None:
        appdata = appdata_dir.resolve()
    elif os.name == "nt" and os.environ.get("APPDATA", "").strip():
        appdata = Path(os.environ["APPDATA"]).resolve()
    elif sys.platform == "darwin":
        appdata = home / "Library" / "Application Support"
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
    return mapping[canonical]


def _load_toml_module() -> Any:
    """兼容 Python 3.10（tomli）与 Python 3.11+（stdlib tomllib）。"""
    try:
        import tomllib
        return tomllib
    except ModuleNotFoundError:
        import tomli  # type: ignore[import-not-found]
        return tomli


def _read_handoff_mcp_entry(target_path: Path, kind: str) -> dict[str, Any] | None:
    """读取客户端配置文件中的 handoff MCP 服务条目；缺失或解析失败返回 None。"""
    if not target_path.is_file():
        return None
    try:
        raw = target_path.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    if not raw.strip():
        return None
    if kind == "codex_toml":
        toml_mod = _load_toml_module()

        try:
            parsed = toml_mod.loads(raw)
        except Exception:
            return None
        srv = (parsed.get("mcp_servers") or {}).get("handoff")
        return srv if isinstance(srv, dict) else None
    try:
        parsed = json.loads(raw)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    if kind == "opencode":
        srv = (parsed.get("mcp") or {}).get("handoff")
    elif kind == "vscode":
        srv = (parsed.get("servers") or {}).get("handoff")
    else:
        srv = (parsed.get("mcpServers") or {}).get("handoff")
    return srv if isinstance(srv, dict) else None


def detect_installed_clients(
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """探测本机已安装及已配置 Handoff MCP 的主流 AI 客户端列表。"""
    home = (home_dir if home_dir is not None else Path.home()).resolve()
    results: list[dict[str, Any]] = []
    for canonical in SUPPORTED_CLIENTS:
        target_path, kind = _mcp_client_config_path(canonical, home_dir=home, appdata_dir=appdata_dir)
        if canonical == "claude_code":
            # ~/.claude.json 的父目录即用户主目录，单独核查 .claude.json 或 ~/.claude 目录以防误判。
            detected = target_path.exists() or (home / ".claude").exists()
        else:
            detected = target_path.exists() or target_path.parent.exists()
        configured = _read_handoff_mcp_entry(target_path, kind) is not None
        results.append(
            {
                "client": canonical,
                "alias": _PRIMARY_ALIAS[canonical],
                "path": str(target_path),
                "detected": bool(detected),
                "configured": bool(configured),
            }
        )
    return results


def _write_mcp_config_at_path(
    target_path: Path,
    kind: str,
    cmd: str,
    args: list[str],
) -> str:
    """非破坏性合并写入单个 MCP 配置文件，返回备份路径（如有）。"""
    backup_path = ""
    if kind == "codex_toml":
        toml_mod = _load_toml_module()

        raw = ""
        if target_path.is_file():
            raw = target_path.read_text(encoding="utf-8-sig")
            if raw.strip():
                toml_mod.loads(raw)
            bak = target_path.with_name(f"{target_path.name}.handoff.bak")
            shutil.copy2(target_path, bak)
            backup_path = str(bak)
        toml_cmd = cmd.replace("\\", "\\\\").replace('"', '\\"')
        toml_args = json.dumps(args, ensure_ascii=False)
        block = f'[mcp_servers.handoff]\ncommand = "{toml_cmd}"\nargs = {toml_args}\n'
        sec_re = re.compile(r"(?ms)^\[mcp_servers\.handoff\]\s*\r?\n.*?(?=^\[|\Z)")
        new_raw = sec_re.sub(lambda _m: block + "\n", raw, count=1) if sec_re.search(raw) else ((raw.rstrip() + "\n\n" + block) if raw.strip() else block)
        toml_mod.loads(new_raw)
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
    *,
    args_override: list[str] | None = None,
) -> dict[str, Any]:
    """非破坏性合并写入 Handoff MCP 配置（自动备份 .handoff.bak），支持简称与规范键。"""
    canonical = resolve_client_key(client)
    target_path, kind = _mcp_client_config_path(canonical, home_dir=home_dir, appdata_dir=appdata_dir)
    cmd, args = resolve_mcp_launch_spec(command_override, args_override=args_override)
    backup_path = _write_mcp_config_at_path(target_path, kind, cmd, args)

    removed_skills = cleanup_legacy_v1_skills(home_dir=home_dir)
    msg = f"已写入 {target_path}" + ("（已自动备份原文件）" if backup_path else "")
    if removed_skills:
        msg += f"，并已清理 {len(removed_skills)} 个旧版 Skill 目录"
    return {
        "ok": True,
        "client": canonical,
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
    srv = _read_handoff_mcp_entry(target_path, kind)
    if srv is None:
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
    *,
    args_override: list[str] | None = None,
) -> dict[str, Any]:
    """幂等清理 v1.x 残留的程序目录旧文件与 Skill 目录，并将仍指向 handoff-cli/mcp-server 的客户端配置迁移至 handoff-mcp。"""
    removed_app_files = cleanup_legacy_v1_app_dir(app_dir=app_dir)
    removed_skills = cleanup_legacy_v1_skills(home_dir=home_dir)
    migrated_clients: list[str] = []
    cmd, args = resolve_mcp_launch_spec(command_override, args_override=args_override)
    checked_paths: set[Path] = set()
    for client in SUPPORTED_CLIENTS:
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
