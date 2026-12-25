"""一键为 10+ AI 客户端写入 Handoff 统一 MCP 服务配置并安装本地 Skill。

彻底告别旧版 `handoff mcp-server` CLI 入口：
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

from hub.core.config import BASE_DIR, RESOURCE_DIR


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

    project_root = BASE_DIR if (BASE_DIR / "skills" / "handoff" / "SKILL.md").exists() else RESOURCE_DIR
    skill_dir = project_root / "skills" / "handoff"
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
        "skill": {
            "local_cmd": f'npx skills add "{project_root}"',
            "github_cmd": "npx skills add kyoron2/handoff-browser",
            "local_skill_dir": str(skill_dir),
            "local_skill_file": str(skill_dir / "SKILL.md"),
        },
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


def install_mcp_config_for_client(
    client: str,
    command_override: str | None = None,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
    include_skill: bool = True,
    source_skill_dir: Path | None = None,
) -> dict[str, Any]:
    """非破坏性合并写入 Handoff MCP 配置（自动备份 .handoff.bak）并同步安装 Skill。"""
    target_path, kind = _mcp_client_config_path(client, home_dir=home_dir, appdata_dir=appdata_dir)
    cmd, args = resolve_mcp_launch_spec(command_override)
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
        new_raw = sec_re.sub(block + "\n", raw, count=1) if sec_re.search(raw) else ((raw.rstrip() + "\n\n" + block) if raw.strip() else block)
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

    skill_installed = False
    skill_paths: list[str] = []
    if include_skill:
        try:
            sk_res = install_skill_locally(home_dir=home_dir, source_skill_dir=source_skill_dir)
            skill_installed = bool(sk_res.get("ok"))
            skill_paths = list(sk_res.get("installed_paths") or [])
        except OSError:
            skill_installed = False

    msg = f"已写入 {target_path}" + ("（已自动备份原文件）" if backup_path else "")
    if skill_installed:
        msg += "，并已同步安装 Skill"
    return {
        "ok": True,
        "client": client,
        "path": str(target_path),
        "backup_path": backup_path,
        "command": cmd,
        "args": args,
        "skill_installed": skill_installed,
        "skill_paths": skill_paths,
        "message": msg,
    }


def install_skill_locally(home_dir: Path | None = None, source_skill_dir: Path | None = None) -> dict[str, Any]:
    """将 Handoff SKILL.md 物理复制到主流本机 Agent Skills 目录（零 Node/npx 依赖）。"""
    src = (source_skill_dir if source_skill_dir is not None else (RESOURCE_DIR / "skills" / "handoff")).resolve()
    if not (src / "SKILL.md").is_file():
        alt = (BASE_DIR / "skills" / "handoff").resolve()
        if (alt / "SKILL.md").is_file():
            src = alt
        else:
            raise FileNotFoundError(f"未找到 Skill 源文件：{src / 'SKILL.md'}")

    home = (home_dir if home_dir is not None else Path.home()).resolve()
    targets = [
        home / ".agents" / "skills" / "handoff",
        home / ".claude" / "skills" / "handoff",
        home / ".cursor" / "skills" / "handoff",
        home / ".gemini" / "skills" / "handoff",
        home / ".gemini" / "antigravity" / "skills" / "handoff",
    ]
    installed: list[str] = []
    for dest in targets:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest, dirs_exist_ok=True)
        installed.append(str(dest))
    return {"ok": True, "source": str(src), "installed_paths": installed, "count": len(installed), "message": f"已安装 Skill 到 {len(installed)} 个目录"}
