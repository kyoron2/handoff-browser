"""AI 护栏、审计日志与高危动作人工审批（HITL）终端治理子命令（guard / audit / hitl）。"""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

from hub.cli.output import (
    bold,
    confirm_action,
    dim,
    emit_json,
    format_timestamp,
    green,
    red,
    render_table,
    yellow,
)
from hub.core.errors import NotFoundError, ValidationError


# ── AI 护栏治理 (guard) ──────────────────────────────────────────────────────


def cmd_guard_status(ctx: Any, _args: argparse.Namespace, *, json_output: bool) -> int:
    global_paused = ctx.ai_guard.is_global_paused()
    leases = ctx.ai_guard.get_active_leases()
    accounts = ctx.accounts.list_accounts()
    label_map = {a["id"]: a["label"] for a in accounts}
    now = time.time()

    account_guards = [
        {
            "id": a["id"],
            "label": a["label"],
            "ai_paused": a["ai_paused"],
            "ai_readonly": a["ai_readonly"],
            "ai_allowed_domains": a["ai_allowed_domains"],
            "has_lease": a["id"] in leases,
        }
        for a in accounts
    ]
    lease_list = [
        {
            **lease,
            "account_label": label_map.get(lease["account_id"], ""),
            "ttl_remaining_s": max(0, int(round(lease["expires_at"] - now))),
        }
        for lease in leases.values()
    ]

    if json_output:
        emit_json(
            {
                "ok": True,
                "global_ai_paused": global_paused,
                "active_leases": lease_list,
                "accounts": account_guards,
            }
        )
        return 0

    state_str = red("PAUSED (全局急停已开启)") if global_paused else green("ACTIVE (正常运行)")
    print(f"{bold('Global AI Guard:')} {state_str}\n")

    print(bold(f"Active AI Leases ({len(lease_list)}):"))
    if lease_list:
        lease_rows = [
            [
                l["account_id"],
                l["account_label"] or "-",
                l["holder_label"] or l["holder_id"],
                str(l["holder_pid"]),
                l["tool_name"] or "-",
                f"{l['ttl_remaining_s']}s",
            ]
            for l in lease_list
        ]
        print(
            render_table(
                ["Account ID", "Label", "Holder", "PID", "Tool", "TTL"],
                lease_rows,
                max_col_widths=[16, 20, 24, 8, 22, 6],
                alignments=["left", "left", "left", "right", "left", "right"],
            )
        )
    else:
        print(dim("  (无活跃 AI 租约)"))

    print()
    print(bold(f"Account Guardrails ({len(account_guards)}):"))
    acc_rows = [
        [
            a["id"],
            a["label"],
            red("paused") if a["ai_paused"] else green("active"),
            yellow("readonly") if a["ai_readonly"] else "rw",
            a["ai_allowed_domains"] or "(unrestricted)",
            yellow("LEASED") if a["has_lease"] else "-",
        ]
        for a in account_guards
    ]
    print(
        render_table(
            ["ID", "Label", "Paused", "Mode", "Allowed Domains", "Lease"],
            acc_rows,
            max_col_widths=[16, 22, 10, 10, 34, 8],
            empty_message="  (暂无账号)",
        )
    )
    return 0


def cmd_guard_pause(ctx: Any, _args: argparse.Namespace, *, json_output: bool) -> int:
    res = ctx.ai_guard.set_global_paused(True)
    if json_output:
        emit_json(res)
        return 0
    print(yellow(f"已开启全局 AI 急停（覆盖 {res['affected_accounts']} 个账号，单账号配置已保留）。"))
    return 0


def cmd_guard_resume(ctx: Any, _args: argparse.Namespace, *, json_output: bool) -> int:
    res = ctx.ai_guard.set_global_paused(False)
    if json_output:
        emit_json(res)
        return 0
    print(green(f"已恢复全局 AI 访问（{res['affected_accounts']} 个账号恢复各自护栏策略）。"))
    return 0


def cmd_guard_set(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    if args.domains is not None and args.clear_domains:
        raise ValidationError("--domains 与 --clear-domains 不能同时使用")

    ai_readonly: bool | None = None
    ai_paused: bool | None = None
    ai_allowed_domains: str | None = None

    if args.preset == "full":
        ai_readonly = False
        ai_paused = False
    elif args.preset == "readonly":
        ai_readonly = True
        ai_paused = False
    elif args.preset == "paused":
        ai_paused = True

    if args.readonly is not None:
        ai_readonly = args.readonly == "on"
    if args.paused is not None:
        ai_paused = args.paused == "on"
    if args.domains is not None:
        ai_allowed_domains = args.domains
    elif args.clear_domains:
        ai_allowed_domains = ""

    if ai_readonly is None and ai_paused is None and ai_allowed_domains is None:
        raise ValidationError("请指定至少一个护栏参数（--preset / --readonly / --paused / --domains / --clear-domains）")

    acc = ctx.accounts.resolve_account(args.account)
    updated = ctx.ai_guard.set_account_guard(
        acc["id"],
        ai_readonly=ai_readonly,
        ai_paused=ai_paused,
        ai_allowed_domains=ai_allowed_domains,
    )
    if json_output:
        emit_json({"ok": True, "guard": updated})
        return 0

    print(
        green(
            f"已更新护栏「{updated['label']}」({updated['id']})："
            f"paused={'on' if updated['ai_paused'] else 'off'}, "
            f"readonly={'on' if updated['ai_readonly'] else 'off'}, "
            f"domains={updated['ai_allowed_domains'] or '(unrestricted)'}"
        )
    )
    return 0


def cmd_guard_release_lease(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc = ctx.accounts.resolve_account(args.account)
    released = ctx.ai_guard.release_lease(acc["id"])
    payload = {"ok": True, "account_id": acc["id"], "label": acc["label"], "released": released}
    if json_output:
        emit_json(payload)
        return 0

    if released:
        print(green(f"已强制释放账号「{acc['label']}」({acc['id']}) 的 AI 租约。"))
    else:
        print(f"账号「{acc['label']}」({acc['id']}) 当前无活跃租约。")
    return 0


# ── 审计日志 (audit) ─────────────────────────────────────────────────────────


def _resolve_optional_account_id(ctx: Any, query: str | None) -> str:
    raw = (query or "").strip()
    if not raw:
        return ""
    try:
        return str(ctx.accounts.resolve_account(raw)["id"])
    except NotFoundError:
        # 兼容查询已删除账号的历史审计记录。
        return raw


def cmd_audit_ls(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc_id = _resolve_optional_account_id(ctx, args.account)
    events = ctx.ai_guard.list_audit_events(
        limit=int(args.limit),
        account_id=acc_id,
        status=args.status or "",
        tool_name=args.tool or "",
        q=args.search or "",
    )
    if json_output:
        emit_json({"ok": True, "events": events, "count": len(events)})
        return 0

    def _color_status(st: str) -> str:
        if st == "ok":
            return green(st)
        if st == "blocked":
            return yellow(st)
        return red(st)

    rows = [
        [
            str(e["id"]),
            format_timestamp(e["ts"]),
            e["account_label"] or e["account_id"] or "-",
            e["tool_name"],
            _color_status(str(e["status"])),
            f"{float(e.get('duration_ms') or 0.0):.0f}ms",
            e["detail"] or "-",
        ]
        for e in events
    ]
    print(
        render_table(
            ["ID", "Time", "Account", "Tool", "Status", "Dur", "Detail"],
            rows,
            max_col_widths=[6, 19, 18, 22, 9, 8, 44],
            alignments=["right", "left", "left", "left", "left", "right", "left"],
            empty_message="暂无匹配的审计日志记录。",
        )
    )
    return 0


def cmd_audit_export(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc_id = _resolve_optional_account_id(ctx, args.account)
    events = ctx.ai_guard.list_audit_events(
        limit=int(args.limit),
        account_id=acc_id,
        status=args.status or "",
    )
    csv_bytes = ctx.ai_guard.export_audit_csv(events)
    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(csv_bytes)

    payload = {"ok": True, "path": str(out_path), "count": len(events), "bytes": len(csv_bytes)}
    if json_output:
        emit_json(payload)
        return 0

    print(green(f"已导出 {len(events)} 条审计日志到：{out_path}"))
    return 0


def cmd_audit_clear(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    if not args.yes and not json_output:
        if not confirm_action("确认清空全部本地 AI 审计日志?", default=False):
            print("已取消清空。")
            return 0

    deleted = ctx.ai_guard.clear_audit_events()
    if json_output:
        emit_json({"ok": True, "deleted": deleted})
        return 0

    print(green(f"已清空 {deleted} 条审计日志记录。"))
    return 0


# ── 高危动作实时人工审批 (hitl) ──────────────────────────────────────────────


def cmd_hitl_rules(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc_id = ""
    if args.account:
        acc_id = str(ctx.accounts.resolve_account(args.account)["id"])
    rules = ctx.ai_guard.list_hitl_rules(account_id=acc_id)
    if json_output:
        emit_json({"ok": True, "rules": rules, "count": len(rules)})
        return 0

    label_map = {a["id"]: a["label"] for a in ctx.accounts.list_accounts()}
    rows = [
        [
            r["id"],
            r["name"],
            r["action_type"],
            label_map.get(r["account_id"], r["account_id"]) if r.get("account_id") else "*",
            r.get("domain_pattern") or "*",
            r.get("match_pattern") or "-",
            f"{r['timeout_sec']}s",
            green("enabled") if r.get("enabled") else dim("disabled"),
        ]
        for r in rules
    ]
    print(
        render_table(
            ["ID", "Name", "Type", "Account", "Domains", "Pattern", "Timeout", "State"],
            rows,
            max_col_widths=[14, 22, 14, 18, 24, 28, 8, 10],
            alignments=["left", "left", "left", "left", "left", "left", "right", "left"],
            empty_message="暂无高危操作审批（HITL）规则（运行 'handoff hitl add-rule --help' 查看创建方式）。",
        )
    )
    return 0


def cmd_hitl_add_rule(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    timeout_sec = int(args.timeout)
    if timeout_sec < 5 or timeout_sec > 600:
        raise ValidationError("审批超时时间必须在 5~600 秒之间")
    acc_id = ""
    if args.account:
        acc_id = str(ctx.accounts.resolve_account(args.account)["id"])

    rule = ctx.ai_guard.save_hitl_rule(
        {
            "name": args.name,
            "account_id": acc_id,
            "domain_pattern": args.domains or "",
            "action_type": args.action_type,
            "match_pattern": args.pattern or "",
            "timeout_sec": timeout_sec,
            "enabled": not bool(args.disabled),
        }
    )
    if json_output:
        emit_json({"ok": True, "rule": rule})
        return 0

    state = "已启用" if rule["enabled"] else "已禁用"
    print(green(f"已创建高危审批规则：{rule['name']} ({rule['id']}) [{rule['action_type']}, {state}]"))
    return 0


def cmd_hitl_rm_rule(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    rule_id = (args.rule_id or "").strip()
    if not rule_id:
        raise ValidationError("请指定要删除的审批规则 ID")
    deleted = ctx.ai_guard.delete_hitl_rule(rule_id)
    if not deleted:
        raise NotFoundError(f"未找到高危审批规则：{rule_id}")
    if json_output:
        emit_json({"ok": True, "deleted": True, "rule_id": rule_id})
        return 0

    print(green(f"已删除高危审批规则：{rule_id}"))
    return 0


def cmd_hitl_ls(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    acc_id = _resolve_optional_account_id(ctx, args.account)
    items = ctx.ai_guard.list_hitl_approvals(
        status=args.status or "",
        account_id=acc_id,
        limit=int(args.limit),
    )
    pending_count = ctx.ai_guard.count_pending_hitl_approvals()
    if json_output:
        emit_json({"ok": True, "approvals": items, "count": len(items), "pending_count": pending_count})
        return 0

    def _color_hitl_status(st: str) -> str:
        if st == "pending":
            return yellow(st)
        if st == "approved":
            return green(st)
        if st in ("rejected", "readonly"):
            return red(st)
        return dim(st)

    rows = [
        [
            it["id"],
            _color_hitl_status(str(it["status"])),
            it["account_label"] or it["account_id"] or "-",
            it["tool_name"],
            it["rule_name"] or it["rule_id"] or "-",
            f"{it['remaining_sec']}s left" if it["status"] == "pending" else format_timestamp(it["created_at"]),
            it["summary"] or "-",
        ]
        for it in items
    ]
    print(
        render_table(
            ["ID", "Status", "Account", "Tool", "Rule", "TTL / Time", "Summary"],
            rows,
            max_col_widths=[14, 10, 18, 20, 20, 19, 44],
            empty_message="暂无匹配的高危操作审批记录。",
        )
    )
    if pending_count > 0:
        print(
            dim(
                f"\n提示：当前有 {pending_count} 条待裁决请求，运行 'handoff hitl decide <approval_id> approve|reject|readonly' 处理。"
            )
        )
    return 0


def cmd_hitl_decide(ctx: Any, args: argparse.Namespace, *, json_output: bool) -> int:
    res = ctx.ai_guard.decide_hitl_approval(
        args.approval_id,
        args.decision,
        note=args.note or "",
    )
    if json_output:
        emit_json({"ok": True, "approval": res})
        return 0

    status_labels = {
        "approved": green("已放行 (approved)"),
        "rejected": red("已拒绝 (rejected)"),
        "readonly": yellow("已拒绝并切换窗口为只读模式 (readonly)"),
    }
    desc = status_labels.get(str(res["status"]), str(res["status"]))
    print(f"审批单 {bold(res['id'])} 裁决完成：{desc}")
    return 0
