"""系统运维、MCP 安装与运行、数据目录管理、备份同步与本地 Web/桌面启动子命令。"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sys
import threading
import webbrowser
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from hub.cli.output import (
    bold,
    cyan,
    dim,
    emit_json,
    green,
    read_secret_input,
    red,
    render_kv,
    render_table,
    yellow,
)
from hub.core.errors import ConflictError, NotFoundError, ValidationError


@contextmanager
def _temp_env(overrides: dict[str, str | None]) -> Iterator[None]:
    """临时覆盖环境变量并在退出时恢复原值，避免跨调用污染。"""
    saved: dict[str, str | None] = {k: os.environ.get(k) for k in overrides}
    try:
        for k, v in overrides.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, prev in saved.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


def _atomic_write_json(path: Path, payload: Any) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    raw = text.encode("utf-8")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, path)
    return len(raw)


# ── MCP 运行与客户端一键配置 (mcp / install-mcp) ─────────────────────────────


def cmd_mcp(
    _ctx: Any,
    _args: argparse.Namespace,
    *,
    json_output: bool,
    data_dir: Path | None = None,
) -> int:
    del json_output
    from hub.mcp.server import run_mcp_stdio, run_mcp_stdio_async

    try:
        if data_dir is None:
            return int(run_mcp_stdio())

        from hub.core.context import AppContext

        with _temp_env({"HANDOFF_DATA_DIR": str(data_dir)}):
            ctx = AppContext.build(db_path=data_dir / "vault.db")
            try:
                return int(asyncio.run(run_mcp_stdio_async(ctx=ctx)))
            finally:
                ctx.db.dispose()
    except KeyboardInterrupt:
        return 0


def cmd_install_mcp(
    _ctx: Any,
    args: argparse.Namespace,
    *,
    json_output: bool,
    data_dir: Path | None = None,
) -> int:
    del data_dir
    from hub.mcp.core_tools import CORE_TOOLS_SPEC
    from hub.mcp.installer import (
        build_unified_mcp_snippets,
        detect_installed_clients,
        install_mcp_config_for_client,
        resolve_client_key,
    )

    if args.uvx and (args.command or args.extra_args):
        raise ValidationError("--uvx 不能与 --command 或 --args 同时使用")
    if args.extra_args and not args.command:
        raise ValidationError("使用 --args 时必须同时指定 --command")
    if args.all_detected and args.client:
        raise ValidationError("不能同时指定单个客户端名称与 --all-detected")

    if args.uvx:
        command_override: str | None = "uvx"
        args_override: list[str] | None = ["--from", "handoff-browser", "handoff-mcp"]
    else:
        command_override = args.command
        args_override = list(args.extra_args) if args.extra_args else None

    prompt_only = bool(getattr(args, "prompt_only", False))

    # 1) --prompt 模式：直接输出可复制发给任意 AI 让它自行配置的完整说明。
    if prompt_only:
        snippets = build_unified_mcp_snippets(
            command_override=command_override,
            tools=CORE_TOOLS_SPEC,
            args_override=args_override,
        )
        if json_output:
            emit_json(
                {
                    "ok": True,
                    "command": snippets["command"],
                    "args": snippets["args"],
                    "ai_prompt": snippets["ai_prompt"],
                }
            )
            return 0
        print(snippets["ai_prompt"])
        return 0

    # 2) 默认无参数模式：列出支持一键写入的客户端（仅 Antigravity）及本机状态。
    if not args.client and not args.all_detected and not args.print_only:
        clients = detect_installed_clients()
        if json_output:
            emit_json(
                {
                    "ok": True,
                    "clients": clients,
                    "count": len(clients),
                    "other_clients_hint": "运行 'handoff install-mcp --prompt' 获取完整项目与 MCP 说明，直接发给其他 AI 自动配置。",
                }
            )
            return 0
        rows = [
            [
                c["alias"],
                c["client"],
                green("yes") if c.get("detected") else dim("no"),
                green("yes") if c.get("configured") else dim("no"),
                c["path"],
            ]
            for c in clients
        ]
        print(
            render_table(
                ["Client", "Key", "Detected", "Configured", "Config Path"],
                rows,
                max_col_widths=[14, 18, 10, 12, 64],
            )
        )
        print(dim("\n提示："))
        print(dim("  - Antigravity 一键写入：handoff install-mcp antigravity"))
        print(dim("  - 其他 AI（Claude Code / Cursor / Codex / VS Code 等）：handoff install-mcp --prompt"))
        print(dim("    将输出的项目说明与 MCP 参数直接发给你的 AI，让它自动完成配置。"))
        return 0

    # 3) --print 模式：仅打印配置片段与发给 AI 的说明，不改写任何文件。
    if args.print_only:
        snippets = build_unified_mcp_snippets(
            command_override=command_override,
            tools=CORE_TOOLS_SPEC,
            args_override=args_override,
        )
        if args.client:
            try:
                key = resolve_client_key(args.client)
                snippet = snippets.get(key) or snippets["generic_json"]
            except ValueError:
                key = "ai_prompt"
                snippet = snippets["ai_prompt"]
            if json_output:
                emit_json(
                    {
                        "ok": True,
                        "client": key,
                        "command": snippets["command"],
                        "args": snippets["args"],
                        "snippet": snippet,
                    }
                )
                return 0
            print(snippet)
            return 0

        if json_output:
            emit_json({"ok": True, **snippets})
            return 0
        print(bold("[Antigravity (mcp_config.json)]"))
        print(snippets["antigravity_json"])
        print()
        print(bold("[其他 AI — 把下面这段话发给你的 AI 让它帮你配]"))
        print(snippets["ai_prompt"])
        return 0

    # 4) --all-detected 模式：为本机检测到的支持一键写入的客户端（Antigravity）写入配置。
    if args.all_detected:
        detected = [c for c in detect_installed_clients() if c.get("detected")]
        results: list[dict[str, Any]] = []
        for item in detected:
            try:
                res = install_mcp_config_for_client(
                    item["client"],
                    command_override=command_override,
                    args_override=args_override,
                )
                results.append(res)
            except Exception as exc:
                results.append({"ok": False, "client": item["client"], "path": item["path"], "error": str(exc)})
        overall_ok = all(r.get("ok") for r in results)
        if json_output:
            emit_json(
                {
                    "ok": overall_ok,
                    "installed": sum(1 for r in results if r.get("ok")),
                    "total_detected": len(detected),
                    "results": results,
                }
            )
            return 0 if overall_ok else 1

        if not detected:
            print(yellow("未检测到本机 Antigravity 配置目录；其他 AI 请运行 'handoff install-mcp --prompt' 复制说明发给 AI 自动配置。"))
            return 0
        for r in results:
            if r.get("ok"):
                print(green(f"[OK] {r['client']}: {r['message']}"))
            else:
                print(red(f"[FAIL] {r['client']}: {r.get('error', '')}", stream=sys.stderr), file=sys.stderr)
        return 0 if overall_ok else 1

    # 5) 单客户端一键写入模式（仅 Antigravity）。
    key = resolve_client_key(args.client)
    res = install_mcp_config_for_client(
        key,
        command_override=command_override,
        args_override=args_override,
    )
    if json_output:
        emit_json(res)
        return 0

    print(green(res["message"]))
    print(f"  command: {res['command']} {' '.join(res['args'])}".rstrip())
    if res.get("backup_path"):
        print(dim(f"  backup : {res['backup_path']}"))
    return 0


# ── 环境诊断 (doctor) ────────────────────────────────────────────────────────


def cmd_doctor(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    report = ctx.system.collect_doctor_report(port=int(args.port))
    if json_output:
        emit_json(report)
        return 0

    overall = green("HEALTHY") if report.get("ok") else yellow("ATTENTION NEEDED")
    print(f"{bold('Handoff Doctor')}  [{overall}]  v{report['version']}\n")

    py = report["python"]
    browsers = report["browsers"]
    pw = report["playwright_mcp"]
    dd = report["data_dir"]
    inv = report["inventory"]
    svc = report["service"]

    print(bold("Environment:"))
    print(
        render_kv(
            [
                ("Python", f"{py['version']} ({py['executable']})"),
                ("Platform", py["platform"]),
                ("Edge", browsers.get("edge") or yellow("not found")),
                ("Chrome", browsers.get("chrome") or dim("not found")),
                ("Playwright MCP", green("available") if pw.get("available") else yellow("unavailable (requires Node/npx)")),
                ("Node / npx", f"{pw.get('node') or '-'} / {pw.get('npx') or '-'}"),
            ],
            indent=2,
        )
    )
    print()
    print(bold("Data & Service:"))
    print(
        render_kv(
            [
                ("Data Dir", f"{dd['path']} (exists={dd['exists']}, vault.db={dd['vault_db_exists']})"),
                ("Storage", f"{report['storage']['total_mb']} MB"),
                (
                    "Inventory",
                    f"{inv['accounts_count']} accounts, {inv['proxy_profiles_count']} proxies, {inv['workspace_sets_count']} sets",
                ),
                ("Web Service", f"{svc['url']} ({'listening' if svc['listening'] else 'stopped'})"),
            ],
            indent=2,
        )
    )
    return 0


# ── 数据目录管理 (data-dir) ──────────────────────────────────────────────────


def cmd_data_dir_show(ctx: Any, _args: argparse.Namespace, *, json_output: bool) -> int:
    info = ctx.system.get_data_dir_info()
    if json_output:
        emit_json({"ok": True, **info})
        return 0

    print(
        render_kv(
            [
                ("Current", info["current"]),
                ("Default", info["default"]),
                ("Custom", "yes" if info["is_custom"] else "no"),
            ]
        )
    )
    legacy = info.get("legacy_candidates") or []
    if legacy:
        print()
        print(yellow("检测到可导入的旧版数据目录："))
        rows = [[c["path"], str(c["accounts_count"]), "yes" if c["has_profiles"] else "no"] for c in legacy]
        print(render_table(["Path", "Accounts", "Profiles"], rows, max_col_widths=[64, 10, 10]))
        print(dim("提示：运行 'handoff data-dir import-legacy <路径>' 一键迁移。"))
    return 0


def cmd_data_dir_set(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    res = ctx.system.change_data_dir(args.path, migrate=bool(args.migrate))
    if json_output:
        emit_json(res)
        return 0

    extra = ""
    if args.migrate:
        extra = f"（已迁移 vault.db={res.get('copied_db', False)}, profiles={res.get('copied_profiles', 0)}）"
    print(green(f"数据目录已切换至：{res['data_dir']}{extra}"))
    return 0


def cmd_data_dir_reset(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    res = ctx.system.change_data_dir("", migrate=bool(args.migrate))
    if json_output:
        emit_json(res)
        return 0

    print(green(f"数据目录已恢复默认：{res['data_dir']}"))
    return 0


def cmd_data_dir_import_legacy(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    res = ctx.system.import_legacy_dir(args.source_dir)
    migrated_playbooks = ctx.playbooks.migrate_legacy_markdown()
    payload = {**res, "migrated_playbooks": migrated_playbooks}
    if json_output:
        emit_json(payload)
        return 0

    pb_suffix = f", playbooks={migrated_playbooks}" if migrated_playbooks else ""
    print(
        green(
            f"旧版数据导入完成：vault.db={res.get('copied_db', False)}, "
            f"profiles={res.get('copied_profiles', 0)}{pb_suffix}"
        )
    )
    return 0


# ── 加密备份与脱敏清单 (backup) ──────────────────────────────────────────────


def cmd_backup_export(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    passphrase = read_secret_input(
        "请输入 .ghub 备份加密口令（至少 6 位，不会回显）: ",
        env_var=args.passphrase_env,
        from_stdin=bool(args.passphrase_stdin),
        confirm_repeat=not (args.passphrase_env or args.passphrase_stdin),
    )
    bundle = ctx.backup.export_portable(passphrase)
    out_path = Path(args.output).expanduser().resolve()
    size = _atomic_write_json(out_path, bundle)

    payload = {"ok": True, "path": str(out_path), "bytes": size}
    if json_output:
        emit_json(payload)
        return 0

    print(green(f"已导出加密备份到：{out_path} ({size} bytes)"))
    return 0


def cmd_backup_import(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    in_path = Path(args.input).expanduser().resolve()
    if not in_path.is_file():
        raise NotFoundError(f"备份文件不存在：{in_path}")
    try:
        bundle = json.loads(in_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValidationError(f"无法解析备份文件：{exc}") from exc
    if not isinstance(bundle, dict):
        raise ValidationError("备份文件格式无效：根节点必须是 JSON 对象")

    passphrase = read_secret_input(
        "请输入 .ghub 备份解密口令（不会回显）: ",
        env_var=args.passphrase_env,
        from_stdin=bool(args.passphrase_stdin),
        confirm_repeat=False,
    )
    res = ctx.backup.import_portable(bundle, passphrase, mode=args.mode)
    if json_output:
        emit_json(res)
        return 0

    print(
        green(
            f"备份导入完成（mode={args.mode}）：accounts={res['accounts']}, "
            f"proxies={res['proxy_profiles']}, sets={res['workspace_sets']}, playbooks={res['playbooks']}"
        )
    )
    if res.get("playbook_errors"):
        for err in res["playbook_errors"]:
            print(yellow(f"  [Playbook 跳过] {err}"))
    return 0


def cmd_backup_export_inventory(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    inv = ctx.accounts.export_inventory()
    out_path = Path(args.output).expanduser().resolve()
    size = _atomic_write_json(out_path, inv)
    payload = {
        "ok": True,
        "path": str(out_path),
        "bytes": size,
        "accounts": len(inv.get("accounts") or []),
        "workspace_sets": len(inv.get("workspace_sets") or []),
    }
    if json_output:
        emit_json(payload)
        return 0

    print(green(f"已导出脱敏清单到：{out_path}（{payload['accounts']} 个账号）"))
    return 0


def cmd_backup_import_inventory(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    in_path = Path(args.input).expanduser().resolve()
    if not in_path.is_file():
        raise NotFoundError(f"清单文件不存在：{in_path}")
    try:
        data = json.loads(in_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValidationError(f"无法解析清单文件：{exc}") from exc

    res = ctx.accounts.import_inventory(data)
    if json_output:
        emit_json(res)
        return 0

    print(green(f"脱敏清单导入完成：新增 {res['created']} 个，跳过 {res['skipped']} 个。"))
    return 0


# ── 本地 Web UI 与原生桌面启动 (web / desktop) ───────────────────────────────


def _probe_host_for_connect(host: str) -> str:
    h = (host or "127.0.0.1").strip()
    return "127.0.0.1" if h in ("0.0.0.0", "::", "") else h


def _port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((_probe_host_for_connect(host), int(port)), timeout=0.4):
            return True
    except OSError:
        return False


def _probe_handoff_health(host: str, port: int) -> dict[str, Any] | None:
    import httpx

    connect_host = _probe_host_for_connect(host)
    try:
        with httpx.Client(trust_env=False, timeout=0.8) as client:
            resp = client.get(f"http://{connect_host}:{int(port)}/api/health")
            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, dict) and data.get("app") == "handoff" else None
    except (httpx.HTTPError, ValueError):
        return None
    return None


def _find_free_port(host: str, start: int) -> int:
    for offset in range(1, 31):
        cand = start + offset
        if cand <= 65535 and not _port_in_use(host, cand):
            return cand
    bind_host = "127.0.0.1" if host in ("", "0.0.0.0") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((bind_host, 0))
        return int(s.getsockname()[1])


def cmd_web(
    _ctx: Any,
    args: argparse.Namespace,
    *,
    json_output: bool,
    data_dir: Path | None = None,
) -> int:
    import uvicorn

    from hub.core.app_factory import create_app
    from hub.core.config import BASE_DIR, resolve_data_dir, resolve_web_dir
    from hub.core.context import AppContext

    host = (args.host or "127.0.0.1").strip()
    is_loopback = host.lower() in ("127.0.0.1", "localhost", "::1")
    if not is_loopback and not bool(getattr(args, "unsafe_allow_remote", False)):
        raise ValidationError(
            f"出于安全红线，默认禁止在非本机地址 '{host}' 监听（避免暴露管理 Token）。"
            "若确认处于隔离内网，请显式传入 --unsafe-allow-remote。"
        )
    requested_port = int(args.port)
    if not (1 <= requested_port <= 65535):
        raise ValidationError(f"无效端口号：{requested_port}")

    expected_data_dir = (
        data_dir.resolve() if data_dir is not None else resolve_data_dir(BASE_DIR).resolve()
    )

    active_port = requested_port
    if _port_in_use(host, active_port):
        health = _probe_handoff_health(host, active_port)
        if health is not None:
            same_data = False
            raw_daemon_dir = str(health.get("data_dir") or "").strip()
            if raw_daemon_dir:
                try:
                    same_data = os.path.normcase(str(Path(raw_daemon_dir).resolve())) == os.path.normcase(str(expected_data_dir))
                except OSError:
                    same_data = False
            if same_data:
                if args.strict_port:
                    raise ConflictError(f"端口 {active_port} 已被另一个 Handoff 实例占用（--strict-port）")
                url = f"http://{_probe_host_for_connect(host)}:{active_port}/"
                if not args.no_open:
                    webbrowser.open(url)
                if json_output:
                    emit_json({"ok": True, "reused": True, "url": url, "port": active_port, "health": health})
                    return 0
                print(cyan(f"检测到已有同数据目录 Handoff 服务正在运行，直接复用：{url}"))
                return 0
            if args.strict_port:
                raise ConflictError(f"端口 {active_port} 已被使用不同数据目录的 Handoff 实例占用（--strict-port）")
            active_port = _find_free_port(host, active_port)
        else:
            if args.strict_port:
                raise ConflictError(f"端口 {active_port} 已被其他程序占用（--strict-port）")
            active_port = _find_free_port(host, active_port)

    url = f"http://{_probe_host_for_connect(host)}:{active_port}/"
    env_overrides: dict[str, str | None] = {
        "HANDOFF_INSIDE_DESKTOP": "1",
        "HANDOFF_PORT": str(active_port),
    }
    if data_dir is not None:
        env_overrides["HANDOFF_DATA_DIR"] = str(data_dir)

    with _temp_env(env_overrides):
        ctx = AppContext.build(db_path=(data_dir / "vault.db") if data_dir is not None else None)
        try:
            web_dir = resolve_web_dir()
            app = create_app(ctx=ctx, web_dir=web_dir)
            uv_config = uvicorn.Config(app, host=host, port=active_port, log_level="warning", log_config=None)
            server = uvicorn.Server(uv_config)

            if json_output:
                emit_json(
                    {
                        "ok": True,
                        "reused": False,
                        "url": url,
                        "host": host,
                        "port": active_port,
                        "data_dir": str(ctx.db.data_dir),
                    }
                )
            else:
                print(green(f"Handoff 本地 Web UI 已启动：{url}"))
                print(dim(f"  数据目录：{ctx.db.data_dir}"))
                print(dim("  按 Ctrl+C 停止服务。"), flush=True)

            if not args.no_open:
                def _open_later() -> None:
                    webbrowser.open(url)

                timer = threading.Timer(0.45, _open_later)
                timer.daemon = True
                timer.start()

            try:
                server.run()
            except KeyboardInterrupt:
                server.should_exit = True
            return 0
        finally:
            ctx.db.dispose()


def cmd_desktop(
    _ctx: Any,
    args: argparse.Namespace,
    *,
    json_output: bool,
    data_dir: Path | None = None,
) -> int:
    import inspect

    if json_output:
        from hub.desktop.main import _missing_desktop_deps

        missing = _missing_desktop_deps(
            need_webview=not bool(args.browser),
            need_tray=not bool(args.no_tray),
        )
        if missing:
            emit_json(
                {
                    "ok": False,
                    "code": "missing_dependency",
                    "missing": missing,
                    "error": (
                        f"缺少桌面 GUI 可选依赖（{', '.join(missing)}）。"
                        '请安装 pip install "handoff-browser[desktop]"，或改用 handoff web。'
                    ),
                }
            )
            return 1

    desktop_argv: list[str] = ["--port", str(int(args.port))]
    if args.browser:
        desktop_argv.append("--browser")
    if args.start_minimized:
        desktop_argv.append("--start-minimized")
    if args.no_tray:
        desktop_argv.append("--no-tray")

    if data_dir is not None:
        with _temp_env({"HANDOFF_DATA_DIR": str(data_dir)}):
            from hub.desktop.main import run_desktop

            if "db_path" in inspect.signature(run_desktop).parameters:
                return int(run_desktop(desktop_argv, db_path=data_dir / "vault.db"))
            return int(run_desktop(desktop_argv))

    from hub.desktop.main import run_desktop

    return int(run_desktop(desktop_argv))
