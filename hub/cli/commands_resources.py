"""资源管理子命令实现：代理预设（proxy）、情景工作区（set）与操作手册（playbook）。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from hub.browser.proxy import (
    probe_proxy_tcp,
    redact_proxy_url,
    test_proxy_connectivity,
    validate_proxy_url,
)
from hub.cli.output import (
    bold,
    dim,
    emit_json,
    green,
    red,
    render_kv,
    render_table,
    yellow,
)
from hub.core.errors import NotFoundError, ValidationError


# ── 代理预设 (proxy) ─────────────────────────────────────────────────────────


def _resolve_proxy_profile(ctx: Any, query: str, *, include_raw_url: bool = False) -> dict[str, Any]:
    raw = (query or "").strip()
    if not raw:
        raise ValidationError("请指定代理预设 ID 或名称")
    profiles = ctx.accounts.list_proxy_profiles(include_raw_url=include_raw_url)
    for prof in profiles:
        if prof["id"] == raw:
            return prof
    low = raw.lower()
    for prof in profiles:
        if str(prof["name"]).lower() == low:
            return prof
    raise NotFoundError(f"未找到代理预设：{raw}")


def cmd_proxy_ls(ctx: Any, _args: argparse.Namespace, *, json_output: bool) -> int:
    profiles = ctx.accounts.list_proxy_profiles(include_raw_url=False)
    if json_output:
        emit_json({"ok": True, "profiles": profiles, "count": len(profiles)})
        return 0

    rows = [
        [
            p["id"],
            p["name"],
            p["proxy_url"],
            "yes" if p.get("has_auth") else "no",
            p.get("note") or "-",
        ]
        for p in profiles
    ]
    print(
        render_table(
            ["ID", "Name", "Proxy", "Auth", "Note"],
            rows,
            max_col_widths=[14, 22, 42, 6, 32],
            empty_message="暂无已保存的代理预设（运行 'handoff proxy save <名称> <代理地址>' 创建）。",
        )
    )
    return 0


def cmd_proxy_save(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    saved = ctx.accounts.save_proxy_profile(
        {
            "id": args.id or "",
            "name": args.name,
            "proxy_url": args.proxy_url,
            "note": args.note or "",
        }
    )
    if json_output:
        emit_json({"ok": True, "profile": saved})
        return 0

    print(green(f"已保存代理预设：{saved['name']} ({saved['id']}) -> {saved['proxy_url']}"))
    return 0


def cmd_proxy_rm(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    prof = _resolve_proxy_profile(ctx, args.profile_id, include_raw_url=False)
    deleted = ctx.accounts.delete_proxy_profile(prof["id"])
    if not deleted:
        raise NotFoundError("代理预设不存在")
    if json_output:
        emit_json({"ok": True, "deleted": True, "profile_id": prof["id"], "name": prof["name"]})
        return 0

    print(green(f"已删除代理预设：{prof['name']} ({prof['id']})"))
    return 0


def cmd_proxy_probe(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    raw_target = (args.target or "").strip()
    if not raw_target:
        raise ValidationError("请提供代理地址或代理预设 ID")

    probe_url = raw_target
    profile_ref = ""
    if "://" not in raw_target and raw_target.lower() != "direct":
        profiles = ctx.accounts.list_proxy_profiles(include_raw_url=True)
        matched = next(
            (p for p in profiles if p["id"] == raw_target or str(p["name"]).lower() == raw_target.lower()),
            None,
        )
        if matched is not None:
            probe_url = str(matched["proxy_url"] or "")
            profile_ref = f"{matched['name']} ({matched['id']})"

    try:
        validated = validate_proxy_url(probe_url)
    except ValueError as exc:
        raise ValidationError(redact_proxy_url(str(exc))) from exc

    timeout = max(0.5, float(args.timeout))
    if args.tcp_only:
        if not validated or validated == "direct":
            res: dict[str, Any] = {
                "ok": True,
                "mode": "direct",
                "reachable": True,
                "latency_ms": 0.0,
                "proxy_display": "direct",
                "error": "",
            }
        else:
            tcp_res = probe_proxy_tcp(validated, timeout=timeout)
            ok = bool(tcp_res.get("reachable"))
            res = {"ok": ok, **tcp_res}
            if not ok:
                res.setdefault("code", "PROXY_UNREACHABLE")
    else:
        res = test_proxy_connectivity(validated or "direct", timeout=timeout)

    if profile_ref:
        res["profile"] = profile_ref

    if json_output:
        emit_json(res)
        return 0 if res.get("ok") else 1

    proxy_display = redact_proxy_url(res.get("proxy_display") or res.get("proxy") or "direct")
    if res.get("ok"):
        print(green(f"代理连通正常：{proxy_display}"))
        pairs: list[tuple[str, Any]] = [
            ("Mode", res.get("mode")),
            ("Latency", f"{res.get('latency_ms', 0)} ms"),
        ]
        if res.get("ip"):
            loc = " ".join(part for part in (res.get("country"), res.get("region"), res.get("city")) if part)
            pairs.append(("Exit IP", res.get("ip")))
            if loc:
                pairs.append(("Location", loc))
            if res.get("isp"):
                pairs.append(("ISP", res.get("isp")))
        print(render_kv(pairs, indent=2))
        return 0

    err_msg = redact_proxy_url(res.get("error") or "探测失败")
    print(red(f"代理探测失败：{proxy_display} — {err_msg}", stream=sys.stderr), file=sys.stderr)
    return 1


# ── 情景组 (set) ─────────────────────────────────────────────────────────────


def _resolve_workspace_set(ctx: Any, query: str) -> dict[str, Any]:
    raw = (query or "").strip()
    if not raw:
        raise ValidationError("请指定情景组 ID 或名称")
    sets = ctx.accounts.list_workspace_sets()
    for ws in sets:
        if ws["id"] == raw:
            return ws
    low = raw.lower()
    for ws in sets:
        if str(ws["name"]).lower() == low:
            return ws
    raise NotFoundError(f"未找到情景组：{raw}")


def cmd_set_ls(ctx: Any, _args: argparse.Namespace, *, json_output: bool) -> int:
    sets = ctx.accounts.list_workspace_sets()
    label_map = {a["id"]: a["label"] for a in ctx.accounts.list_accounts()}
    if json_output:
        emit_json({"ok": True, "workspace_sets": sets, "count": len(sets)})
        return 0

    rows = [
        [
            ws["id"],
            ws["name"],
            str(len(ws["account_ids"])),
            ", ".join(label_map.get(aid, aid) for aid in ws["account_ids"]) or "-",
            ws.get("color") or "-",
        ]
        for ws in sets
    ]
    print(
        render_table(
            ["ID", "Name", "Count", "Accounts", "Color"],
            rows,
            max_col_widths=[14, 22, 6, 48, 10],
            alignments=["left", "left", "right", "left", "left"],
            empty_message="暂无已保存的情景组（运行 'handoff set save <名称> -a <账号>' 创建）。",
        )
    )
    return 0


def cmd_set_save(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    resolved_ids: list[str] = []
    for query in args.accounts or []:
        acc = ctx.accounts.resolve_account(query)
        if acc["id"] not in resolved_ids:
            resolved_ids.append(acc["id"])

    saved = ctx.accounts.save_workspace_set(
        {
            "id": args.id or "",
            "name": args.name,
            "account_ids": resolved_ids,
            "color": args.color or "",
        }
    )
    if json_output:
        emit_json({"ok": True, "workspace_set": saved})
        return 0

    print(green(f"已保存情景组：{saved['name']} ({saved['id']})，包含 {len(saved['account_ids'])} 个账号"))
    return 0


def cmd_set_rm(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    ws = _resolve_workspace_set(ctx, args.target)
    deleted = ctx.accounts.delete_workspace_set(ws["id"])
    if not deleted:
        raise NotFoundError("情景组不存在")
    if json_output:
        emit_json({"ok": True, "deleted": True, "set_id": ws["id"], "name": ws["name"]})
        return 0

    print(green(f"已删除情景组：{ws['name']} ({ws['id']})"))
    return 0


def cmd_set_open(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    ws = _resolve_workspace_set(ctx, args.target)
    res = ctx.browser.launch_multiple(ws["account_ids"], enable_cdp=not bool(args.no_cdp))
    all_failed = bool(ws["account_ids"]) and int(res.get("launched") or 0) == 0
    payload = {"set_id": ws["id"], "name": ws["name"], **res}
    if all_failed:
        payload["ok"] = False
    if json_output:
        emit_json(payload)
        return 1 if all_failed else 0

    if all_failed:
        print(
            red(f"情景组「{ws['name']}」启动失败：成功 0/{len(ws['account_ids'])}", stream=sys.stderr),
            file=sys.stderr,
        )
    else:
        print(green(f"情景组「{ws['name']}」启动完成：成功 {res['launched']}/{len(ws['account_ids'])}"))
    for item in res.get("results") or []:
        if not item.get("ok"):
            print(
                red(f"  [失败] {item['account_id']}: {redact_proxy_url(item.get('error', ''))}", stream=sys.stderr),
                file=sys.stderr,
            )
    return 1 if all_failed else 0


def cmd_set_stop(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    ws = _resolve_workspace_set(ctx, args.target)
    res = ctx.browser.stop_multiple(ws["account_ids"])
    payload = {"set_id": ws["id"], "name": ws["name"], **res}
    if json_output:
        emit_json(payload)
        return 0

    print(green(f"情景组「{ws['name']}」已停止 {res['stopped']}/{len(ws['account_ids'])} 个窗口。"))
    return 0


# ── 操作手册 (playbook) ──────────────────────────────────────────────────────


def _resolve_playbook_ref(ctx: Any, ref: str) -> tuple[str, str]:
    raw = (ref or "").strip()
    if not raw:
        raise ValidationError("请指定手册标识 <site/slug>")
    if "/" in raw:
        site, slug = raw.split("/", 1)
        return site.strip(), slug.strip()
    low = raw.lower()
    matches = [
        pb for pb in ctx.playbooks.list_all()
        if pb["slug"].lower() == low or pb["name"].lower() == low
    ]
    if len(matches) == 1:
        return str(matches[0]["site"]), str(matches[0]["slug"])
    if len(matches) > 1:
        ids = ", ".join(m["id"] for m in matches)
        raise ValidationError(f"手册标识不唯一 '{raw}'，请使用完整 site/slug：{ids}")
    raise NotFoundError(f"未找到手册：{raw}")


def cmd_playbook_ls(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    if args.templates:
        templates = ctx.playbooks.list_templates()
        if json_output:
            emit_json({"ok": True, "templates": templates, "count": len(templates)})
            return 0
        rows = [[t["id"], t["name"], t["site"], t["description"]] for t in templates]
        print(
            render_table(
                ["Template ID", "Name", "Site", "Description"],
                rows,
                max_col_widths=[24, 24, 22, 48],
            )
        )
        return 0

    if args.account:
        acc = ctx.accounts.resolve_account(args.account)
        items = ctx.playbooks.list_for_account(acc["id"], account_url=acc["app_url"])
    else:
        items = ctx.playbooks.list_all()

    if json_output:
        emit_json({"ok": True, "playbooks": items, "count": len(items)})
        return 0

    rows = [
        [
            p["id"],
            p["name"],
            p["scope"],
            green(p["status"]) if p["status"] == "verified" else yellow(p["status"]),
            p["source"],
            yellow(str(len(p["risk_warnings"]))) if p.get("risk_warnings") else "0",
        ]
        for p in items
    ]
    print(
        render_table(
            ["ID (site/slug)", "Name", "Scope", "Status", "Source", "Risks"],
            rows,
            max_col_widths=[34, 24, 9, 10, 8, 6],
            alignments=["left", "left", "left", "left", "left", "right"],
            empty_message="暂无已保存的操作手册（可运行 'handoff playbook ls --templates' 查看内置模板）。",
        )
    )
    return 0


def cmd_playbook_show(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    site, slug = _resolve_playbook_ref(ctx, args.target)
    pb = ctx.playbooks.get(site, slug)
    if pb is None:
        raise NotFoundError(f"未找到手册：{args.target}")

    if json_output:
        emit_json({"ok": True, "playbook": pb})
        return 0

    print(bold(f"{pb['name']} ({pb['id']})"))
    print(
        render_kv(
            [
                ("ID", pb["id"]),
                ("Site", pb["site"]),
                ("Scope", pb["scope"]),
                ("Account ID", pb["account_id"] or "-"),
                ("Status", pb["status"]),
                ("Source", pb["source"]),
                ("Description", pb["description"] or "-"),
                ("Risk Warnings", ", ".join(pb["risk_warnings"]) if pb["risk_warnings"] else "none"),
            ],
            indent=2,
        )
    )
    print(dim("-" * 60))
    print(pb["content"])
    return 0


def cmd_playbook_save(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    if args.content is not None and args.file is not None:
        raise ValidationError("--content 与 --file 不能同时使用")

    if args.file is not None:
        if args.file == "-":
            content = sys.stdin.read()
        else:
            src = Path(args.file).expanduser().resolve()
            if not src.is_file():
                raise NotFoundError(f"手册正文文件不存在：{src}")
            content = src.read_text(encoding="utf-8")
    elif args.content is not None:
        content = args.content
    elif not sys.stdin.isatty():
        content = sys.stdin.read()
    else:
        raise ValidationError("请通过 --content 或 --file 提供手册正文")

    acc: dict[str, Any] | None = None
    if args.account:
        acc = ctx.accounts.resolve_account(args.account)

    scope = args.scope if args.scope is not None else ("account" if acc is not None else "all")
    saved = ctx.playbooks.save(
        name=args.name,
        description=args.description or "",
        content=content,
        account_id=acc["id"] if acc is not None else None,
        site=args.site or None,
        url=acc["app_url"] if acc is not None else None,
        scope=scope,
        source="user",
        status=args.status or "verified",
    )
    if json_output:
        emit_json({"ok": True, "playbook": saved})
        return 0

    print(green(f"已保存手册：{saved['name']} ({saved['id']}) [{saved['status']}]"))
    if saved.get("risk_warnings"):
        print(yellow("  安全扫描提示：" + ", ".join(saved["risk_warnings"])))
    return 0


def cmd_playbook_verify(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    site, slug = _resolve_playbook_ref(ctx, args.target)
    verified = ctx.playbooks.verify(site, slug)
    if json_output:
        emit_json({"ok": True, "playbook": verified})
        return 0

    print(green(f"已将手册标记为 verified：{verified['name']} ({verified['id']})"))
    return 0


def cmd_playbook_rm(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    site, slug = _resolve_playbook_ref(ctx, args.target)
    deleted = ctx.playbooks.delete(site, slug)
    if not deleted:
        raise NotFoundError(f"未找到手册：{args.target}")
    pb_id = f"{site}/{slug}"
    if json_output:
        emit_json({"ok": True, "deleted": True, "id": pb_id})
        return 0

    print(green(f"已删除手册：{pb_id}"))
    return 0
