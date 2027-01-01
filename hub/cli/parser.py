"""Handoff 独立 CLI 参数解析树定义。

所有根解析器、分组解析器与叶子子命令均共享同一份全局父解析器（使用 ``default=argparse.SUPPRESS``），
保证 ``--json``、``--data-dir`` 与 ``--version`` 无论放在子命令前还是子命令后都能被准确解析。
"""

from __future__ import annotations

import argparse
from typing import NoReturn

from hub.cli import (
    commands_accounts,
    commands_governance,
    commands_resources,
    commands_system,
)


class CLIUsageError(Exception):
    """命令行参数或用法错误（映射为退出码 2）。"""


class HandoffArgumentParser(argparse.ArgumentParser):
    """将 argparse 参数错误转换为可统一格式化（含 --json 输出）的异常。"""

    def error(self, message: str) -> NoReturn:
        raise CLIUsageError(message)


def _make_global_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "-V",
        "--version",
        dest="show_version",
        action="store_true",
        default=argparse.SUPPRESS,
        help="显示版本号并退出",
    )
    parent.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        default=argparse.SUPPRESS,
        help="以结构化 JSON 格式输出",
    )
    parent.add_argument(
        "--data-dir",
        dest="data_dir",
        metavar="PATH",
        default=argparse.SUPPRESS,
        help="临时指定数据目录（vault.db + profiles/），不修改全局 config.json",
    )
    return parent


def _add_account_commands(
    subparsers: argparse._SubParsersAction[HandoffArgumentParser],
    gp: argparse.ArgumentParser,
) -> None:
    # ls
    p_ls = subparsers.add_parser("ls", parents=[gp], help="列出所有独立窗口账号与实时状态")
    p_ls.add_argument("--running", action="store_true", help="仅显示运行中的窗口")
    p_ls.add_argument("--tag", action="append", help="按标签筛选（可重复指定）")
    p_ls.add_argument("--search", default="", help="按名称/邮箱/备注/标签模糊搜索")
    p_ls.set_defaults(handler=commands_accounts.cmd_ls, needs_ctx=True)

    # show
    p_show = subparsers.add_parser("show", parents=[gp], help="查看单个账号的非敏感详情、运行态与护栏")
    p_show.add_argument("account", help="账号 ID、名称、邮箱或唯一前缀")
    p_show.set_defaults(handler=commands_accounts.cmd_show, needs_ctx=True)

    # add
    p_add = subparsers.add_parser("add", parents=[gp], help="新建独立窗口账号")
    p_add.add_argument("label", help="账号显示名称")
    p_add.add_argument("--id", dest="id", default="", help="自定义稳定账号 ID（可选）")
    p_add.add_argument("--email", default="", help="关联邮箱")
    p_add.add_argument("--url", default="https://mail.google.com", help="默认打开网址")
    p_add.add_argument("--browser", choices=["edge", "chrome"], default="edge", help="浏览器内核")
    p_add.add_argument("--tier", choices=["hot", "cold"], default="cold", help="分层标记")
    p_add.add_argument("--proxy", default="", help="独立代理地址（支持 direct 或 http/https/socks5）")
    p_add.add_argument("--proxy-profile", default="", help="绑定已保存的代理预设 ID 或名称")
    p_add.add_argument("--tag", action="append", help="标签（可重复指定）")
    p_add.add_argument("--notes", default="", help="备注")
    p_add.add_argument("--color", default="", help="颜色标记（#RRGGBB）")
    p_add.add_argument("--pin", action="store_true", help="置顶显示")
    p_add.add_argument("--totp-secret", default="", help="2FA TOTP Base32 密钥或 otpauth:// 链接")
    p_add.add_argument("--prompt-password", action="store_true", help="交互式无回显录入密码")
    p_add.add_argument("--password-stdin", action="store_true", help="从标准输入读取一行密码")
    p_add.set_defaults(handler=commands_accounts.cmd_add, needs_ctx=True)

    # edit
    p_edit = subparsers.add_parser("edit", parents=[gp], help="修改账号配置、标签或保险库凭据")
    p_edit.add_argument("account", help="账号 ID、名称或邮箱")
    p_edit.add_argument("--label", default=None, help="修改名称")
    p_edit.add_argument("--email", default=None, help="修改邮箱")
    p_edit.add_argument("--url", default=None, help="修改默认网址")
    p_edit.add_argument("--browser", choices=["edge", "chrome"], default=None, help="切换浏览器")
    p_edit.add_argument("--tier", choices=["hot", "cold"], default=None, help="修改分层")
    p_edit.add_argument("--proxy", default=None, help="设置或清空独立代理（传空串继承全局）")
    p_edit.add_argument("--proxy-profile", default=None, help="绑定或解绑代理预设（传空串解绑）")
    p_edit.add_argument("--tags", default=None, help="全量覆写标签（逗号分隔）")
    p_edit.add_argument("--add-tag", action="append", help="追加标签（可重复）")
    p_edit.add_argument("--remove-tag", action="append", help="移除标签（可重复）")
    p_edit.add_argument("--notes", default=None, help="修改备注")
    p_edit.add_argument("--color", default=None, help="修改颜色（#RRGGBB）")
    pin_grp = p_edit.add_mutually_exclusive_group()
    pin_grp.add_argument("--pin", action="store_true", help="置顶账号")
    pin_grp.add_argument("--unpin", action="store_true", help="取消置顶")
    p_edit.add_argument("--prompt-password", action="store_true", help="交互式设置新密码")
    p_edit.add_argument("--clear-password", action="store_true", help="清空已存密码")
    p_edit.add_argument("--totp-secret", default=None, help="设置新的 2FA TOTP 密钥")
    p_edit.add_argument("--clear-totp", action="store_true", help="清空已存 2FA TOTP 密钥")
    p_edit.set_defaults(handler=commands_accounts.cmd_edit, needs_ctx=True)

    # rm
    p_rm = subparsers.add_parser("rm", parents=[gp], help="停止并删除账号")
    p_rm.add_argument("account", help="账号 ID、名称或邮箱")
    p_rm.add_argument("--delete-profile", action="store_true", help="同时删除本地 profiles/ 目录")
    p_rm.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")
    p_rm.set_defaults(handler=commands_accounts.cmd_rm, needs_ctx=True)

    # login
    p_login = subparsers.add_parser("login", parents=[gp], help="打开纯净零 CDP 窗口完成人工登录接力")
    p_login.add_argument("account", nargs="?", default=None, help="已有账号（留空则新建账号）")
    p_login.add_argument("--url", default=None, help="目标登录网址")
    p_login.add_argument("--label", default=None, help="账号名称")
    p_login.add_argument("--email", default=None, help="账号邮箱")
    p_login.add_argument("--browser", choices=["edge", "chrome"], default=None, help="浏览器内核")
    p_login.add_argument("--proxy", default=None, help="临时或新建使用的代理地址")
    p_login.add_argument("--tag", action="append", help="标签（可重复）")
    p_login.add_argument("--notes", default=None, help="备注")
    p_login.add_argument("--no-cdp", action="store_true", help="登录完成后不自动重新挂载 CDP")
    p_login.add_argument("--no-wait", action="store_true", help="打开纯净窗口后立即返回，稍后运行 complete-login")
    p_login.set_defaults(handler=commands_accounts.cmd_login, needs_ctx=True)

    # complete-login
    p_cl = subparsers.add_parser("complete-login", parents=[gp], help="完成 --no-wait 模式发起的登录接力")
    p_cl.add_argument("account", help="账号 ID、名称或邮箱")
    p_cl.add_argument("--url", default=None, help="接管后打开的网址")
    p_cl.add_argument("--label", default=None, help="更新账号名称")
    p_cl.add_argument("--email", default=None, help="手动指定邮箱")
    p_cl.add_argument("--notes", default=None, help="更新备注")
    p_cl.add_argument("--tag", action="append", help="更新标签（可重复）")
    p_cl.add_argument("--no-cdp", action="store_true", help="仅刷新登录态与邮箱，不重新启动 CDP 窗口")
    p_cl.set_defaults(handler=commands_accounts.cmd_complete_login, needs_ctx=True)

    # open
    p_open = subparsers.add_parser("open", parents=[gp], help="启动或复用独立浏览器窗口")
    p_open.add_argument("account", help="账号 ID、名称或邮箱")
    p_open.add_argument("--url", default=None, help="启动后打开的指定网址")
    cdp_grp = p_open.add_mutually_exclusive_group()
    cdp_grp.add_argument("--cdp", action="store_true", help="开启本机 CDP 调试端口（默认开启）")
    cdp_grp.add_argument("--no-cdp", action="store_true", help="以无 CDP 纯净模式启动")
    cdp_grp.add_argument("--clean", action="store_true", help="--no-cdp 的别名")
    p_open.add_argument("--app", action="store_true", help="以独立应用（--app）窗口模式启动")
    p_open.add_argument("--minimized", action="store_true", help="最小化启动")
    p_open.add_argument("--no-delegate", action="store_true", help="禁止委托给运行中的桌面端拉起")
    p_open.set_defaults(handler=commands_accounts.cmd_open, needs_ctx=True)

    # stop
    p_stop = subparsers.add_parser("stop", parents=[gp], help="优雅关闭一个或多个独立窗口")
    p_stop.add_argument("accounts", nargs="*", help="要停止的账号列表")
    p_stop.add_argument("--all", action="store_true", help="停止全部运行中的独立窗口")
    p_stop.set_defaults(handler=commands_accounts.cmd_stop, needs_ctx=True)

    # tabs
    p_tabs = subparsers.add_parser("tabs", parents=[gp], help="查看运行中窗口的标签页或打开新标签页")
    p_tabs.add_argument("account", help="账号 ID、名称或邮箱")
    p_tabs.add_argument("--open", dest="open_url", default=None, help="在该独立窗口中打开指定 URL")
    p_tabs.set_defaults(handler=commands_accounts.cmd_tabs, needs_ctx=True)

    # cdp
    p_cdp = subparsers.add_parser("cdp", parents=[gp], help="查询账号实时 CDP 调试端点")
    p_cdp.add_argument("account", help="账号 ID、名称或邮箱")
    p_cdp.add_argument("--launch", action="store_true", help="若尚未开启 CDP 则自动启动窗口")
    p_cdp.set_defaults(handler=commands_accounts.cmd_cdp, needs_ctx=True)

    # health
    p_health = subparsers.add_parser("health", parents=[gp], help="零 Cookie 巡检窗口登录健康状态")
    p_health.add_argument("accounts", nargs="*", help="指定要巡检的账号（留空默认巡检全部）")
    p_health.add_argument("--all", action="store_true", help="巡检全部账号")
    p_health.add_argument("--timeout", type=float, default=4.0, help="单个窗口探活超时（秒）")
    p_health.set_defaults(handler=commands_accounts.cmd_health, needs_ctx=True)

    # clear-cache
    p_cc = subparsers.add_parser("clear-cache", parents=[gp], help="安全清理空闲窗口的浏览器缓存目录")
    p_cc.add_argument("accounts", nargs="*", help="要清理缓存的账号列表")
    p_cc.add_argument("--all-idle", action="store_true", help="清理全部未运行窗口的缓存")
    p_cc.set_defaults(handler=commands_accounts.cmd_clear_cache, needs_ctx=True)

    # totp
    p_totp = subparsers.add_parser("totp", parents=[gp], help="生成当前 6 位 2FA 动态验证码（不暴露密钥）")
    p_totp.add_argument("account", help="账号 ID、名称或邮箱")
    p_totp.add_argument("--copy", action="store_true", help="安全复制到系统剪贴板")
    p_totp.add_argument("--clear-after", type=int, default=30, help="剪贴板计划清空秒数（默认 30）")
    p_totp.set_defaults(handler=commands_accounts.cmd_totp, needs_ctx=True)


def _add_resource_commands(
    subparsers: argparse._SubParsersAction[HandoffArgumentParser],
    gp: argparse.ArgumentParser,
) -> None:
    # proxy
    p_proxy = subparsers.add_parser("proxy", parents=[gp], help="管理可复用代理预设与连通性探测")
    p_proxy.set_defaults(_group_parser=p_proxy, _group_name="proxy")
    sp_proxy = p_proxy.add_subparsers(dest="proxy_action", metavar="<action>")

    p_pls = sp_proxy.add_parser("ls", parents=[gp], help="列出全部代理预设（已脱敏）")
    p_pls.set_defaults(handler=commands_resources.cmd_proxy_ls, needs_ctx=True)

    p_psave = sp_proxy.add_parser("save", parents=[gp], help="创建或更新代理预设")
    p_psave.add_argument("name", help="代理预设名称")
    p_psave.add_argument("proxy_url", help="代理地址（http/https/socks5/socks5h）")
    p_psave.add_argument("--id", dest="id", default="", help="指定已有预设 ID 执行更新")
    p_psave.add_argument("--note", default="", help="备注说明")
    p_psave.set_defaults(handler=commands_resources.cmd_proxy_save, needs_ctx=True)

    p_prm = sp_proxy.add_parser("rm", parents=[gp], help="删除代理预设并解绑关联账号")
    p_prm.add_argument("profile_id", help="代理预设 ID 或名称")
    p_prm.set_defaults(handler=commands_resources.cmd_proxy_rm, needs_ctx=True)

    p_pprobe = sp_proxy.add_parser("probe", parents=[gp], help="探测代理或预设的连通性与出口 IP")
    p_pprobe.add_argument("target", help="代理 URL、direct 或已保存的代理预设 ID/名称")
    p_pprobe.add_argument("--tcp-only", action="store_true", help="仅做轻量 TCP 握手探测")
    p_pprobe.add_argument("--timeout", type=float, default=6.0, help="探测超时时间（秒）")
    p_pprobe.set_defaults(handler=commands_resources.cmd_proxy_probe, needs_ctx=True)

    # set (workspace sets)
    p_set = subparsers.add_parser("set", parents=[gp], help="管理情景工作区（批量启停账号组）")
    p_set.set_defaults(_group_parser=p_set, _group_name="set")
    sp_set = p_set.add_subparsers(dest="set_action", metavar="<action>")

    p_sls = sp_set.add_parser("ls", parents=[gp], help="列出全部情景组")
    p_sls.set_defaults(handler=commands_resources.cmd_set_ls, needs_ctx=True)

    p_ssave = sp_set.add_parser("save", parents=[gp], help="创建或更新情景组")
    p_ssave.add_argument("name", help="情景组名称")
    p_ssave.add_argument("-a", "--account", dest="accounts", action="append", help="成员账号（可重复指定）")
    p_ssave.add_argument("--id", dest="id", default="", help="已有情景组 ID（更新模式）")
    p_ssave.add_argument("--color", default="", help="分组颜色标记")
    p_ssave.set_defaults(handler=commands_resources.cmd_set_save, needs_ctx=True)

    p_srm = sp_set.add_parser("rm", parents=[gp], help="删除情景组")
    p_srm.add_argument("target", help="情景组 ID 或名称")
    p_srm.set_defaults(handler=commands_resources.cmd_set_rm, needs_ctx=True)

    p_sopen = sp_set.add_parser("open", parents=[gp], help="一键启动情景组内全部账号窗口")
    p_sopen.add_argument("target", help="情景组 ID 或名称")
    p_sopen.add_argument("--no-cdp", action="store_true", help="以无 CDP 纯净模式批量启动")
    p_sopen.set_defaults(handler=commands_resources.cmd_set_open, needs_ctx=True)

    p_sstop = sp_set.add_parser("stop", parents=[gp], help="一键停止情景组内全部账号窗口")
    p_sstop.add_argument("target", help="情景组 ID 或名称")
    p_sstop.set_defaults(handler=commands_resources.cmd_set_stop, needs_ctx=True)

    # playbook
    p_pb = subparsers.add_parser("playbook", parents=[gp], help="管理站点与账号可复用 AI 操作手册")
    p_pb.set_defaults(_group_parser=p_pb, _group_name="playbook")
    sp_pb = p_pb.add_subparsers(dest="playbook_action", metavar="<action>")

    p_pbls = sp_pb.add_parser("ls", parents=[gp], help="列出操作手册或内置模板")
    p_pbls.add_argument("--account", default="", help="仅显示适用于指定账号的手册")
    p_pbls.add_argument("--templates", action="store_true", help="列出内置示例模板")
    p_pbls.set_defaults(handler=commands_resources.cmd_playbook_ls, needs_ctx=True)

    p_pbshow = sp_pb.add_parser("show", parents=[gp], help="查看操作手册完整正文与风险扫描结果")
    p_pbshow.add_argument("target", help="手册标识 <site/slug>")
    p_pbshow.set_defaults(handler=commands_resources.cmd_playbook_show, needs_ctx=True)

    p_pbsave = sp_pb.add_parser("save", parents=[gp], help="创建或更新操作手册")
    p_pbsave.add_argument("name", help="手册名称")
    p_pbsave.add_argument("--site", default="", help="目标站点域名（如 mail.google.com）")
    p_pbsave.add_argument("--account", default="", help="绑定的账号 ID/名称/邮箱")
    p_pbsave.add_argument("--scope", choices=["account", "all"], default=None, help="作用域（account 或 all）")
    p_pbsave.add_argument("--description", default="", help="简短用途说明")
    p_pbsave.add_argument("--content", default=None, help="手册 Markdown 正文")
    p_pbsave.add_argument("--file", default=None, help="从 Markdown 文件读取正文（传 '-' 读取 stdin）")
    p_pbsave.add_argument("--status", choices=["verified", "draft"], default="verified", help="审定状态")
    p_pbsave.set_defaults(handler=commands_resources.cmd_playbook_save, needs_ctx=True)

    p_pbver = sp_pb.add_parser("verify", parents=[gp], help="将草稿手册审定为 verified")
    p_pbver.add_argument("target", help="手册标识 <site/slug>")
    p_pbver.set_defaults(handler=commands_resources.cmd_playbook_verify, needs_ctx=True)

    p_pbrm = sp_pb.add_parser("rm", parents=[gp], help="删除指定操作手册")
    p_pbrm.add_argument("target", help="手册标识 <site/slug>")
    p_pbrm.set_defaults(handler=commands_resources.cmd_playbook_rm, needs_ctx=True)


def _add_governance_commands(
    subparsers: argparse._SubParsersAction[HandoffArgumentParser],
    gp: argparse.ArgumentParser,
) -> None:
    # guard
    p_guard = subparsers.add_parser("guard", parents=[gp], help="终端人工控制 AI 护栏、急停与租约")
    p_guard.set_defaults(_group_parser=p_guard, _group_name="guard")
    sp_guard = p_guard.add_subparsers(dest="guard_action", metavar="<action>")

    p_gstat = sp_guard.add_parser("status", parents=[gp], help="查看全局急停、活跃租约与各账号护栏")
    p_gstat.set_defaults(handler=commands_governance.cmd_guard_status, needs_ctx=True)

    p_gpause = sp_guard.add_parser("pause", parents=[gp], help="立即开启全局 AI 急停")
    p_gpause.set_defaults(handler=commands_governance.cmd_guard_pause, needs_ctx=True)

    p_gresume = sp_guard.add_parser("resume", parents=[gp], help="关闭全局 AI 急停并恢复访问")
    p_gresume.set_defaults(handler=commands_governance.cmd_guard_resume, needs_ctx=True)

    p_gset = sp_guard.add_parser("set", parents=[gp], help="设置单个账号的 AI 只读/暂停/域名白名单")
    p_gset.add_argument("account", help="账号 ID、名称或邮箱")
    p_gset.add_argument("--readonly", choices=["on", "off"], default=None, help="开关只读模式")
    p_gset.add_argument("--paused", choices=["on", "off"], default=None, help="开关单账号 AI 暂停")
    p_gset.add_argument("--domains", default=None, help="允许域名白名单（逗号分隔，如 'a.com,*.b.com'）")
    p_gset.add_argument("--clear-domains", action="store_true", help="清空域名白名单（不限制域名）")
    p_gset.add_argument("--preset", choices=["full", "readonly", "paused"], default=None, help="快捷护栏预设")
    p_gset.set_defaults(handler=commands_governance.cmd_guard_set, needs_ctx=True)

    p_grel = sp_guard.add_parser("release-lease", parents=[gp], help="强制释放卡死的账号 AI 租约")
    p_grel.add_argument("account", help="账号 ID、名称或邮箱")
    p_grel.set_defaults(handler=commands_governance.cmd_guard_release_lease, needs_ctx=True)

    # audit
    p_audit = subparsers.add_parser("audit", parents=[gp], help="查询、导出或清空 AI 操作审计日志")
    p_audit.set_defaults(_group_parser=p_audit, _group_name="audit")
    sp_audit = p_audit.add_subparsers(dest="audit_action", metavar="<action>")

    p_als = sp_audit.add_parser("ls", parents=[gp], help="列出最近的 AI 审计事件")
    p_als.add_argument("--limit", type=int, default=50, help="返回条数上限（默认 50）")
    p_als.add_argument("--account", default="", help="按账号筛选")
    p_als.add_argument("--status", default="", help="按状态筛选（ok / blocked / error）")
    p_als.add_argument("--tool", default="", help="按工具名子串筛选")
    p_als.add_argument("--search", default="", help="按详情/工具名/账号名搜索")
    p_als.set_defaults(handler=commands_governance.cmd_audit_ls, needs_ctx=True)

    p_aexp = sp_audit.add_parser("export", parents=[gp], help="导出防公式注入的审计 CSV 文件")
    p_aexp.add_argument("output", help="输出 CSV 文件路径")
    p_aexp.add_argument("--limit", type=int, default=2000, help="导出最大条数（默认 2000）")
    p_aexp.add_argument("--account", default="", help="按账号筛选")
    p_aexp.add_argument("--status", default="", help="按状态筛选")
    p_aexp.set_defaults(handler=commands_governance.cmd_audit_export, needs_ctx=True)

    p_aclr = sp_audit.add_parser("clear", parents=[gp], help="清空本地审计日志")
    p_aclr.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")
    p_aclr.set_defaults(handler=commands_governance.cmd_audit_clear, needs_ctx=True)


def _add_system_commands(
    subparsers: argparse._SubParsersAction[HandoffArgumentParser],
    gp: argparse.ArgumentParser,
) -> None:
    # mcp
    p_mcp = subparsers.add_parser("mcp", parents=[gp], help="以 stdio 模式运行统一 Handoff MCP 服务")
    p_mcp.set_defaults(handler=commands_system.cmd_mcp, needs_ctx=False)

    # install-mcp
    p_imcp = subparsers.add_parser("install-mcp", parents=[gp], help="检测或一键写入 AI 客户端 MCP 配置")
    p_imcp.add_argument("client", nargs="?", default=None, help="目标客户端（如 claude, cursor, antigravity, codex, vscode）")
    p_imcp.add_argument("--all-detected", action="store_true", help="自动安装到本机检测到的全部客户端")
    p_imcp.add_argument("--print", dest="print_only", action="store_true", help="仅打印配置片段，不改写本地文件")
    p_imcp.add_argument("--uvx", action="store_true", help="使用 uvx --from handoff-browser handoff-mcp 启动")
    p_imcp.add_argument("--command", default=None, help="自定义 MCP 可执行命令")
    p_imcp.add_argument("--args", dest="extra_args", action="append", help="自定义启动参数（可重复指定）")
    p_imcp.set_defaults(handler=commands_system.cmd_install_mcp, needs_ctx=False)

    # doctor
    p_doc = subparsers.add_parser("doctor", parents=[gp], help="运行环境、浏览器与数据目录只读健康诊断")
    p_doc.add_argument("--port", type=int, default=18420, help="检查本地服务端口（默认 18420）")
    p_doc.set_defaults(handler=commands_system.cmd_doctor, needs_ctx=True)

    # data-dir
    p_dd = subparsers.add_parser("data-dir", parents=[gp], help="查看、切换或导入 Handoff 数据目录")
    p_dd.set_defaults(_group_parser=p_dd, _group_name="data-dir")
    sp_dd = p_dd.add_subparsers(dest="data_dir_action", metavar="<action>")

    p_ddshow = sp_dd.add_parser("show", parents=[gp], help="显示当前与默认数据目录信息")
    p_ddshow.set_defaults(handler=commands_system.cmd_data_dir_show, needs_ctx=True)

    p_ddset = sp_dd.add_parser("set", parents=[gp], help="设置自定义数据目录")
    p_ddset.add_argument("path", help="目标数据目录路径")
    p_ddset.add_argument("--migrate", action="store_true", help="安全迁移当前 vault.db 与 profiles/ 到新目录")
    p_ddset.set_defaults(handler=commands_system.cmd_data_dir_set, needs_ctx=True)

    p_ddrst = sp_dd.add_parser("reset", parents=[gp], help="恢复默认数据目录")
    p_ddrst.add_argument("--migrate", action="store_true", help="将当前数据迁移回默认目录")
    p_ddrst.set_defaults(handler=commands_system.cmd_data_dir_reset, needs_ctx=True)

    p_ddimp = sp_dd.add_parser("import-legacy", parents=[gp], help="从旧版目录导入 vault.db 与 profiles/")
    p_ddimp.add_argument("source_dir", help="包含 vault.db 的旧数据目录")
    p_ddimp.set_defaults(handler=commands_system.cmd_data_dir_import_legacy, needs_ctx=True)

    # backup
    p_bak = subparsers.add_parser("backup", parents=[gp], help="便携加密备份（.ghub）与脱敏清单导入导出")
    p_bak.set_defaults(_group_parser=p_bak, _group_name="backup")
    sp_bak = p_bak.add_subparsers(dest="backup_action", metavar="<action>")

    p_bexp = sp_bak.add_parser("export", parents=[gp], help="导出加密便携备份文件（.ghub）")
    p_bexp.add_argument("output", help="输出 .ghub 文件路径")
    p_bexp.add_argument("--passphrase-env", default=None, help="从指定环境变量读取加密口令")
    p_bexp.add_argument("--passphrase-stdin", action="store_true", help="从标准输入读取一行加密口令")
    p_bexp.set_defaults(handler=commands_system.cmd_backup_export, needs_ctx=True)

    p_bimp = sp_bak.add_parser("import", parents=[gp], help="导入加密便携备份文件（.ghub）")
    p_bimp.add_argument("input", help="输入 .ghub 文件路径")
    p_bimp.add_argument("--mode", choices=["merge", "replace"], default="merge", help="导入模式（merge / replace）")
    p_bimp.add_argument("--passphrase-env", default=None, help="从指定环境变量读取解密口令")
    p_bimp.add_argument("--passphrase-stdin", action="store_true", help="从标准输入读取一行解密口令")
    p_bimp.set_defaults(handler=commands_system.cmd_backup_import, needs_ctx=True)

    p_biexp = sp_bak.add_parser("export-inventory", parents=[gp], help="导出 100%% 脱敏账号清单 JSON")
    p_biexp.add_argument("output", help="输出 JSON 文件路径")
    p_biexp.set_defaults(handler=commands_system.cmd_backup_export_inventory, needs_ctx=True)

    p_biimp = sp_bak.add_parser("import-inventory", parents=[gp], help="从脱敏清单 JSON 导入账号")
    p_biimp.add_argument("input", help="输入 JSON 文件路径")
    p_biimp.set_defaults(handler=commands_system.cmd_backup_import_inventory, needs_ctx=True)

    # web
    p_web = subparsers.add_parser("web", parents=[gp], help="启动无桌面依赖的本地 Web 管理界面")
    p_web.add_argument("--host", default="127.0.0.1", help="监听主机地址（默认 127.0.0.1）")
    p_web.add_argument("--port", type=int, default=18420, help="监听端口（默认 18420）")
    p_web.add_argument("--no-open", action="store_true", help="启动后不自动打开系统浏览器")
    p_web.add_argument("--strict-port", action="store_true", help="端口被占用时直接报错，不复用或自动换端口")
    p_web.set_defaults(handler=commands_system.cmd_web, needs_ctx=False)

    # desktop
    p_desk = subparsers.add_parser("desktop", parents=[gp], help="启动原生桌面端窗口（需安装 [desktop] 扩展）")
    p_desk.add_argument("--port", type=int, default=18420, help="本地服务端口（默认 18420）")
    p_desk.add_argument("--browser", action="store_true", help="以系统浏览器模式启动")
    p_desk.add_argument("--start-minimized", action="store_true", help="启动时最小化到托盘")
    p_desk.add_argument("--no-tray", action="store_true", help="禁用系统托盘")
    p_desk.set_defaults(handler=commands_system.cmd_desktop, needs_ctx=False)


def build_parser() -> HandoffArgumentParser:
    """构建完整的 Handoff CLI 参数解析树。"""
    gp = _make_global_parent()
    parser = HandoffArgumentParser(
        prog="handoff",
        parents=[gp],
        description="Handoff — 跨平台独立浏览器窗口管理与统一 AI MCP 桥接 CLI",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    _add_account_commands(subparsers, gp)
    _add_resource_commands(subparsers, gp)
    _add_governance_commands(subparsers, gp)
    _add_system_commands(subparsers, gp)
    return parser
