"""账号、独立窗口生命周期、纯净登录接力、健康巡检与 2FA TOTP 子命令实现。"""

from __future__ import annotations

import argparse
import sys
from typing import Any
from urllib.parse import urlparse

from hub.accounts.schemas import normalize_tags
from hub.browser.proxy import redact_proxy_url, validate_proxy_url
from hub.cli.output import (
    bold,
    confirm_action,
    cyan,
    dim,
    emit_json,
    format_timestamp,
    green,
    red,
    render_kv,
    render_table,
    yellow,
)
from hub.core.crypto import copy_secret_to_clipboard, generate_totp
from hub.core.errors import NotFoundError, ValidationError


def _resolve_proxy_profile_id(ctx: Any, query: str) -> str:
    raw = (query or "").strip()
    if not raw:
        return ""
    profiles = ctx.accounts.list_proxy_profiles(include_raw_url=False)
    for prof in profiles:
        if prof["id"] == raw:
            return str(prof["id"])
    low = raw.lower()
    for prof in profiles:
        if str(prof["name"]).lower() == low:
            return str(prof["id"])
    raise NotFoundError(f"未找到代理预设：{raw}")


def _format_guard_summary(acc: dict[str, Any]) -> str:
    flags: list[str] = []
    if acc.get("ai_paused"):
        flags.append("paused")
    if acc.get("ai_readonly"):
        flags.append("readonly")
    domains = str(acc.get("ai_allowed_domains") or "").strip()
    if domains:
        cnt = len([d for d in domains.split(",") if d.strip()])
        flags.append(f"domains({cnt})")
    return ",".join(flags) if flags else "full"


def _format_status(running: bool, cdp_port: int | None) -> str:
    if not running and not cdp_port:
        return dim("stopped")
    if cdp_port:
        return green(f"running (CDP:{cdp_port})")
    return cyan("running (clean)")


def cmd_ls(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    running_set = set(ctx.browser.running_ids())
    cdp_ports = ctx.browser.running_cdp_ports()
    global_paused = ctx.ai_guard.is_global_paused()
    raw_accounts = ctx.accounts.list_accounts()

    filter_tags = [t.strip().lower() for t in (args.tag or []) if str(t).strip()]
    search_q = (args.search or "").strip().lower()

    items: list[dict[str, Any]] = []
    for acc in raw_accounts:
        is_running = acc["id"] in running_set or acc["id"] in cdp_ports
        cdp_port = cdp_ports.get(acc["id"])
        if args.running and not is_running:
            continue
        if filter_tags:
            acc_tags_low = {str(t).lower() for t in acc.get("tags") or []}
            if not all(ft in acc_tags_low for ft in filter_tags):
                continue
        if search_q:
            hay = " ".join(
                [
                    acc["id"],
                    acc["label"],
                    acc["email"],
                    acc["notes"],
                    acc["app_url"],
                    " ".join(acc.get("tags") or []),
                ]
            ).lower()
            if search_q not in hay:
                continue
        items.append({**acc, "running": is_running, "cdp_port": cdp_port})

    if json_output:
        emit_json({"ok": True, "accounts": items, "count": len(items), "global_ai_paused": global_paused})
        return 0

    if global_paused:
        print(yellow("[!] 全局 AI 急停已开启（运行 'handoff guard resume' 恢复）"))

    rows = [
        [
            ("*" if a.get("pinned") else "") + a["id"],
            a["label"],
            a["email"] or "-",
            a["browser"],
            _format_status(bool(a["running"]), a["cdp_port"]),
            _format_guard_summary(a),
            ", ".join(a.get("tags") or []) or "-",
            str(a.get("open_count") or 0),
        ]
        for a in items
    ]
    table = render_table(
        ["ID", "Label", "Email", "Browser", "Status", "Guardrails", "Tags", "Opens"],
        rows,
        max_col_widths=[18, 22, 28, 8, 22, 22, 24, 6],
        alignments=["left", "left", "left", "left", "left", "left", "left", "right"],
        empty_message="暂无匹配的独立窗口账号（运行 'handoff add <名称>' 或 'handoff login' 创建）。",
    )
    print(table)
    return 0


def cmd_show(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc = ctx.accounts.resolve_account(args.account)
    running_ids = set(ctx.browser.running_ids())
    cdp_info = ctx.browser.get_cdp_info(acc["id"], force=True)
    is_running = acc["id"] in running_ids or cdp_info is not None
    size_mb = ctx.browser.profile_size_mb(acc["id"])
    playbooks = ctx.playbooks.list_for_account(acc["id"], account_url=acc["app_url"])
    global_paused = ctx.ai_guard.is_global_paused()
    active_lease = ctx.ai_guard.get_active_leases().get(acc["id"])

    proxy_profile_name = ""
    if acc.get("proxy_profile_id"):
        prof = ctx.accounts.get_proxy_profile(acc["proxy_profile_id"], include_raw_url=False)
        if prof:
            proxy_profile_name = f"{prof['name']} ({prof['id']})"

    payload = {
        "ok": True,
        "account": acc,
        "runtime": {
            "running": is_running,
            "cdp": cdp_info,
            "size_mb": size_mb,
        },
        "guardrails": {
            "global_ai_paused": global_paused,
            "ai_paused": acc["ai_paused"],
            "ai_readonly": acc["ai_readonly"],
            "ai_allowed_domains": acc["ai_allowed_domains"],
            "active_lease": active_lease,
        },
        "playbooks": [
            {"id": p["id"], "name": p["name"], "status": p["status"], "scope": p["scope"], "description": p["description"]}
            for p in playbooks
        ],
    }

    if json_output:
        emit_json(payload)
        return 0

    print(bold(f"{acc['label']} ({acc['id']})"))
    vault_flags = [
        name
        for name, present in (
            ("password", acc.get("has_password")),
            ("totp", acc.get("has_totp")),
            ("backup_codes", acc.get("has_backup_codes")),
            ("extra_keys", acc.get("has_extra_keys")),
        )
        if present
    ]
    cdp_text = (
        f"{cdp_info['cdp_http']} (ready={cdp_info['ready']})"
        if cdp_info
        else "-"
    )
    lease_text = (
        f"{active_lease['holder_label'] or active_lease['holder_id']} (pid={active_lease['holder_pid']}, tool={active_lease['tool_name']})"
        if active_lease
        else "-"
    )
    print(
        render_kv(
            [
                ("ID", acc["id"]),
                ("Label", acc["label"]),
                ("Email", acc["email"] or "-"),
                ("Browser", acc["browser"]),
                ("Tier", acc["tier"]),
                ("Pinned", "yes" if acc["pinned"] else "no"),
                ("URL", acc["app_url"]),
                ("Proxy", acc["proxy_url"] or "(inherit/default)"),
                ("Proxy Profile", proxy_profile_name or acc["proxy_profile_id"] or "-"),
                ("Tags", ", ".join(acc["tags"]) or "-"),
                ("Notes", acc["notes"] or "-"),
                ("Vault Secrets", ", ".join(vault_flags) if vault_flags else "none"),
                ("Status", _format_status(is_running, cdp_info["cdp_port"] if cdp_info else None)),
                ("CDP", cdp_text),
                ("Profile Size", f"{size_mb:.1f} MB"),
                ("Opens", f"{acc['open_count']} (last: {format_timestamp(acc['last_opened_at'])})"),
                ("Created", format_timestamp(acc["created_at"])),
                ("Updated", format_timestamp(acc["updated_at"])),
                ("Global AI Pause", "PAUSED" if global_paused else "active"),
                ("AI Guardrails", _format_guard_summary(acc)),
                ("Allowed Domains", acc["ai_allowed_domains"] or "(unrestricted)"),
                ("Active AI Lease", lease_text),
                ("Playbooks", f"{len(playbooks)} ({', '.join(p['id'] for p in playbooks)})" if playbooks else "0"),
            ],
            indent=2,
        )
    )
    return 0


def cmd_add(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    if args.prompt_password and args.password_stdin:
        raise ValidationError("--prompt-password 与 --password-stdin 不能同时使用")

    password = ""
    if args.prompt_password:
        from hub.cli.output import read_secret_input

        password = read_secret_input("请输入账号密码（不会回显）: ", confirm_repeat=True)
    elif args.password_stdin:
        from hub.cli.output import read_secret_input

        password = read_secret_input("", from_stdin=True)

    proxy_profile_id = _resolve_proxy_profile_id(ctx, args.proxy_profile) if args.proxy_profile else ""

    data: dict[str, Any] = {
        "label": args.label,
        "email": args.email or "",
        "app_url": args.url or "https://mail.google.com",
        "browser": args.browser or "edge",
        "tier": args.tier or "cold",
        "proxy_url": args.proxy or "",
        "proxy_profile_id": proxy_profile_id,
        "tags": normalize_tags(args.tag or []),
        "notes": args.notes or "",
        "pinned": bool(args.pin),
    }
    if args.id:
        data["id"] = args.id
    if args.color:
        data["color"] = args.color
    if password:
        data["password"] = password
    if args.totp_secret:
        data["totp_secret"] = args.totp_secret

    created = ctx.accounts.create_account(data)
    if json_output:
        emit_json({"ok": True, "account": created})
        return 0

    print(green(f"已创建独立窗口账号：{created['label']} ({created['id']})"))
    return 0


def cmd_edit(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    if args.prompt_password and args.clear_password:
        raise ValidationError("--prompt-password 与 --clear-password 不能同时使用")
    if args.totp_secret is not None and args.clear_totp:
        raise ValidationError("--totp-secret 与 --clear-totp 不能同时使用")

    acc = ctx.accounts.resolve_account(args.account)
    updates: dict[str, Any] = {}

    if args.label is not None:
        updates["label"] = args.label
    if args.email is not None:
        updates["email"] = args.email
    if args.url is not None:
        updates["app_url"] = args.url
    if args.browser is not None:
        updates["browser"] = args.browser
    if args.tier is not None:
        updates["tier"] = args.tier
    if args.proxy is not None:
        updates["proxy_url"] = args.proxy
    if args.proxy_profile is not None:
        updates["proxy_profile_id"] = _resolve_proxy_profile_id(ctx, args.proxy_profile) if args.proxy_profile.strip() else ""
    if args.notes is not None:
        updates["notes"] = args.notes
    if args.color is not None:
        updates["color"] = args.color
    if args.pin:
        updates["pinned"] = True
    elif args.unpin:
        updates["pinned"] = False

    if args.tags is not None or args.add_tag or args.remove_tag:
        base_tags = normalize_tags(args.tags) if args.tags is not None else list(acc.get("tags") or [])
        if args.add_tag:
            base_tags = normalize_tags(base_tags + normalize_tags(args.add_tag))
        if args.remove_tag:
            rm_set = set(normalize_tags(args.remove_tag))
            base_tags = [t for t in base_tags if t not in rm_set]
        updates["tags"] = base_tags

    if args.prompt_password:
        from hub.cli.output import read_secret_input

        updates["password"] = read_secret_input("请输入新密码（不会回显）: ", confirm_repeat=True)
    elif args.clear_password:
        updates["password"] = ""

    if args.totp_secret is not None:
        updates["totp_secret"] = args.totp_secret
    elif args.clear_totp:
        updates["totp_secret"] = ""

    if not updates:
        raise ValidationError("未指定任何要修改的字段")

    updated = ctx.accounts.update_account(acc["id"], updates)
    if json_output:
        emit_json({"ok": True, "account": updated})
        return 0

    print(green(f"已更新账号：{updated['label']} ({updated['id']})"))
    return 0


def cmd_rm(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc = ctx.accounts.resolve_account(args.account)
    if not args.yes and not json_output:
        warn = "（并彻底删除本地浏览器配置目录 profiles/）" if args.delete_profile else "（保留本地浏览器配置目录）"
        if not confirm_action(f"确认删除账号「{acc['label']}」({acc['id']}){warn}?", default=False):
            print("已取消删除。")
            return 0

    ctx.browser.stop(acc["id"])
    deleted = ctx.accounts.delete_account(acc["id"])
    if not deleted:
        raise NotFoundError("账号不存在")
    if args.delete_profile:
        ctx.browser.delete_profile_dir(acc["id"])

    payload = {
        "ok": True,
        "deleted": True,
        "account_id": acc["id"],
        "label": acc["label"],
        "profile_deleted": bool(args.delete_profile),
    }
    if json_output:
        emit_json(payload)
        return 0

    suffix = "（已同步清理本地配置目录）" if args.delete_profile else ""
    print(green(f"已删除账号：{acc['label']} ({acc['id']}){suffix}"))
    return 0


def _finalize_login(
    ctx: Any,
    acc: dict[str, Any],
    *,
    url: str | None = None,
    label: str | None = None,
    email: str | None = None,
    notes: str | None = None,
    tags: list[str] | None = None,
    attach_cdp: bool = True,
) -> dict[str, Any]:
    ctx.browser.stop(acc["id"])
    detected = ctx.browser.poll_official_login(acc["id"])
    updates: dict[str, Any] = {}
    if label is not None:
        updates["label"] = label
    if notes is not None:
        updates["notes"] = notes
    if tags is not None:
        updates["tags"] = normalize_tags(tags)
    if email or detected.get("email"):
        updates["email"] = str(email or detected.get("email") or "")
    if updates:
        acc = ctx.accounts.update_account(acc["id"], updates)
    cdp_res: dict[str, Any] = {}
    if attach_cdp:
        cdp_res = ctx.browser.launch(acc["id"], target_url=url, enable_cdp=True, minimize=False)
    return {
        "ok": True,
        "account": acc,
        "detected_email": str(detected.get("email") or ""),
        "cdp": cdp_res,
    }


def cmd_login(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    if args.account:
        acc = ctx.accounts.resolve_account(args.account)
        target_url = (args.url or "").strip() or acc["app_url"]
        browser = args.browser or acc["browser"]
        if args.proxy is not None:
            try:
                proxy_url = validate_proxy_url(args.proxy)
            except ValueError as exc:
                raise ValidationError(redact_proxy_url(str(exc))) from exc
        else:
            proxy_url = ctx.accounts.resolve_proxy_for_account(acc["id"])
        ctx.browser.stop(acc["id"])
    else:
        target_url = (args.url or "").strip() or "https://mail.google.com"
        parsed_host = (urlparse(target_url).hostname or "").strip()
        fallback_label = parsed_host[4:] if parsed_host.startswith("www.") else (parsed_host or "新窗口")
        acc = ctx.accounts.create_account(
            {
                "label": args.label or fallback_label,
                "email": args.email or "",
                "browser": args.browser or "edge",
                "proxy_url": args.proxy or "",
                "app_url": target_url,
                "tags": normalize_tags(args.tag or []),
                "notes": args.notes or "",
            }
        )
        browser = acc["browser"]
        proxy_url = ctx.accounts.resolve_proxy_for_account(acc["id"])

    login_win = ctx.browser.start_official_login(
        profile_id=acc["id"],
        browser=browser,
        proxy_url=proxy_url,
        start_url=target_url,
    )

    if args.no_wait:
        next_cmd = f"handoff complete-login {acc['id']}"
        payload = {
            "ok": True,
            "waiting": False,
            "account_id": acc["id"],
            "label": acc["label"],
            "login_window": login_win,
            "next_command": next_cmd,
        }
        if json_output:
            emit_json(payload)
            return 0
        print(green(f"已打开纯净无 CDP 登录窗口：{acc['label']} ({acc['id']})"))
        print(f"完成登录后请运行：{bold(next_cmd)}")
        return 0

    prompt_stream = sys.stderr if json_output else sys.stdout
    print(
        f"已在纯净零 CDP 窗口打开「{acc['label']}」({acc['id']}) -> {target_url}",
        file=prompt_stream,
    )
    print("请在浏览器窗口中完成登录，然后按 Enter 继续（Ctrl+C 取消）...", file=prompt_stream, flush=True)
    try:
        input()
    except EOFError:
        pass

    result = _finalize_login(
        ctx,
        acc,
        url=args.url,
        label=args.label,
        email=args.email,
        notes=args.notes,
        tags=args.tag if args.tag else None,
        attach_cdp=not args.no_cdp,
    )
    if json_output:
        emit_json(result)
        return 0

    final_acc = result["account"]
    print(green(f"登录接力完成：{final_acc['label']} ({final_acc['id']})"))
    if result["detected_email"]:
        print(f"  识别邮箱：{result['detected_email']}")
    if result["cdp"].get("cdp_http"):
        print(f"  CDP 地址：{result['cdp']['cdp_http']}")
    return 0


def cmd_complete_login(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc = ctx.accounts.resolve_account(args.account)
    result = _finalize_login(
        ctx,
        acc,
        url=args.url,
        label=args.label,
        email=args.email,
        notes=args.notes,
        tags=args.tag if args.tag else None,
        attach_cdp=not args.no_cdp,
    )
    if json_output:
        emit_json(result)
        return 0

    final_acc = result["account"]
    print(green(f"登录接力完成：{final_acc['label']} ({final_acc['id']})"))
    if result["detected_email"]:
        print(f"  识别邮箱：{result['detected_email']}")
    if result["cdp"].get("cdp_http"):
        print(f"  CDP 地址：{result['cdp']['cdp_http']}")
    return 0


def cmd_open(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc = ctx.accounts.resolve_account(args.account)
    enable_cdp = not bool(args.no_cdp or args.clean)
    restart_for_cdp = bool(getattr(args, "restart_for_cdp", False))
    if not enable_cdp and restart_for_cdp:
        raise ValidationError("--restart-for-cdp 不能与 --no-cdp / --clean 同时使用")
    res = ctx.browser.launch(
        acc["id"],
        mode="app" if args.app else "normal",
        target_url=args.url,
        enable_cdp=enable_cdp,
        minimize=bool(args.minimized),
        allow_delegate=not bool(args.no_delegate),
        restart_if_no_cdp=restart_for_cdp,
    )
    if json_output:
        emit_json(res)
        return 0

    status = "已复用" if res.get("reused") else "已启动"
    extra = f" | CDP: {res['cdp_http']}" if res.get("cdp_http") else " | clean"
    print(green(f"{status}独立窗口：{acc['label']} ({acc['id']}){extra}"))
    return 0


def cmd_stop(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    if not args.all and not args.accounts:
        raise ValidationError("请指定至少一个账号，或使用 --all 停止全部运行中的窗口")

    if args.all:
        ids = ctx.browser.running_ids()
        # 补齐仅以 CDP 端口存活的窗口 ID
        for aid in ctx.browser.running_cdp_ports(force=True):
            if aid not in ids:
                ids.append(aid)
    else:
        ids = []
        for q in args.accounts:
            acc = ctx.accounts.resolve_account(q)
            if acc["id"] not in ids:
                ids.append(acc["id"])

    res = ctx.browser.stop_multiple(ids)
    if json_output:
        emit_json(res)
        return 0

    if not ids:
        print("当前没有运行中的独立窗口。")
        return 0
    print(green(f"已处理 {len(ids)} 个窗口，成功停止 {res['stopped']} 个。"))
    return 0


def cmd_tabs(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc = ctx.accounts.resolve_account(args.account)
    if args.open_url:
        res = ctx.browser.open_url(acc["id"], args.open_url)
        if json_output:
            emit_json({"account_id": acc["id"], **res})
            return 0
        print(green(f"已在「{acc['label']}」中打开：{res['url']}"))
        return 0

    tabs = ctx.browser.list_tabs(acc["id"])
    if json_output:
        emit_json({"ok": True, "account_id": acc["id"], "label": acc["label"], "tabs": tabs, "count": len(tabs)})
        return 0

    rows = [[str(i + 1), t.get("title") or "(untitled)", t.get("url") or ""] for i, t in enumerate(tabs)]
    print(
        render_table(
            ["#", "Title", "URL"],
            rows,
            max_col_widths=[4, 36, 72],
            alignments=["right", "left", "left"],
            empty_message=f"窗口「{acc['label']}」当前没有打开的页面标签。",
        )
    )
    return 0


def cmd_cdp(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc = ctx.accounts.resolve_account(args.account)
    info = ctx.browser.get_cdp_info(acc["id"], force=True)
    restart_for_cdp = bool(getattr(args, "restart_for_cdp", False))
    if (not info or not info.get("ready")) and (args.launch or restart_for_cdp):
        launched = ctx.browser.launch(
            acc["id"],
            enable_cdp=True,
            minimize=False,
            restart_if_no_cdp=restart_for_cdp,
        )
        info = {
            "ready": bool(launched.get("cdp_http")),
            "cdp_port": launched.get("cdp_port"),
            "cdp_http": launched.get("cdp_http", ""),
            "cdp_ws": launched.get("cdp_ws", ""),
            "launched": not bool(launched.get("reused")),
        }

    if not info or not info.get("ready"):
        raise NotFoundError(
            f"账号「{acc['label']}」未开启就绪的 CDP 端口（可加 --launch 自动启动，或加 --restart-for-cdp 重启无 CDP 窗口）"
        )

    payload = {"ok": True, "account_id": acc["id"], "label": acc["label"], **info}
    if json_output:
        emit_json(payload)
        return 0

    print(
        render_kv(
            [
                ("Account", f"{acc['label']} ({acc['id']})"),
                ("CDP Port", info.get("cdp_port")),
                ("CDP HTTP", info.get("cdp_http")),
                ("CDP WS", info.get("cdp_ws") or "-"),
            ]
        )
    )
    return 0


def cmd_health(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    all_accounts = ctx.accounts.list_accounts()
    label_map = {a["id"]: a["label"] for a in all_accounts}

    if args.all or not args.accounts:
        ids = [a["id"] for a in all_accounts]
    else:
        ids = []
        for q in args.accounts:
            acc = ctx.accounts.resolve_account(q)
            if acc["id"] not in ids:
                ids.append(acc["id"])
                label_map[acc["id"]] = acc["label"]

    results = ctx.browser.batch_check_health(ids, timeout=float(args.timeout))
    enriched = [{"label": label_map.get(r["account_id"], ""), **r} for r in results]
    if json_output:
        emit_json({"ok": True, "results": enriched, "count": len(enriched)})
        return 0

    def _color_status(st: str) -> str:
        if st == "healthy":
            return green(st)
        if st == "needs_login":
            return yellow(st)
        if st == "unknown":
            return red(st)
        return dim(st)

    rows = [
        [
            r["account_id"],
            r["label"],
            _color_status(str(r.get("status") or "unknown")),
            str(r.get("tabs_checked") or 0),
            r.get("reason") or "-",
            r.get("matched_url") or "-",
        ]
        for r in enriched
    ]
    print(
        render_table(
            ["ID", "Label", "Status", "Tabs", "Reason", "Matched URL"],
            rows,
            max_col_widths=[16, 20, 14, 5, 30, 42],
            alignments=["left", "left", "left", "right", "left", "left"],
            empty_message="暂无可巡检的账号。",
        )
    )
    return 0


def cmd_clear_cache(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    if not args.all_idle and not args.accounts:
        raise ValidationError("请指定至少一个账号，或使用 --all-idle 清理全部空闲窗口缓存")

    if args.all_idle:
        running = set(ctx.browser.running_ids()) | set(ctx.browser.running_cdp_ports(force=True).keys())
        ids = [a["id"] for a in ctx.accounts.list_accounts() if a["id"] not in running]
    else:
        ids = []
        for q in args.accounts:
            acc = ctx.accounts.resolve_account(q)
            if acc["id"] not in ids:
                ids.append(acc["id"])

    res = ctx.browser.batch_clear_cache(ids)
    results = res.get("results") or []
    cleaned = int(res["cleaned"]) if "cleaned" in res else sum(1 for r in results if r.get("ok"))
    all_failed = (not bool(args.all_idle)) and len(ids) > 0 and cleaned == 0
    payload = dict(res)
    if all_failed:
        payload["ok"] = False

    if json_output:
        emit_json(payload)
        return 1 if all_failed else 0

    if not ids:
        print("没有可清理的空闲独立窗口。")
        return 0
    rows = [
        [
            r.get("account_id", ""),
            green("ok") if r.get("ok") else red("error"),
            f"{float(r.get('freed_mb') or 0.0):.2f} MB",
            f"{float(r.get('size_mb') or 0.0):.1f} MB" if r.get("ok") else str(r.get("error") or ""),
        ]
        for r in results
    ]
    print(
        render_table(
            ["Account ID", "Result", "Freed", "Size / Error"],
            rows,
            alignments=["left", "left", "right", "left"],
        )
    )
    if all_failed:
        print(
            red("清理失败：指定窗口均未能清理缓存（运行中的窗口需先停止）。", stream=sys.stderr),
            file=sys.stderr,
        )
        return 1
    print(green(f"累计释放缓存：{res['freed_mb']:.2f} MB"))
    return 0


def cmd_totp(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc = ctx.accounts.resolve_account(args.account)
    secret = ctx.accounts.get_account_secrets(acc["id"]).get("totp_secret", "")
    if not secret:
        raise NotFoundError(f"账号「{acc['label']}」尚未配置 2FA TOTP 密钥")

    totp = generate_totp(secret)
    copied = False
    if args.copy:
        copy_secret_to_clipboard(str(totp["code"]), clear_after_seconds=max(0, int(args.clear_after)))
        copied = True

    # 严禁暴露 raw TOTP secret，仅输出 6 位动态验证码与剩余秒数。
    payload = {
        "ok": True,
        "account_id": acc["id"],
        "label": acc["label"],
        "code": totp["code"],
        "remaining": totp["remaining"],
        "period": totp["period"],
        "copied": copied,
    }
    if json_output:
        emit_json(payload)
        return 0

    suffix = "（已复制到剪贴板）" if copied else ""
    print(f"{bold(str(totp['code']))}  (剩余 {totp['remaining']}s / {totp['period']}s) {suffix}".rstrip())
    return 0
