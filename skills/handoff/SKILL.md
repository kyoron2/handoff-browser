---
name: handoff
description: 通过 Handoff 统一 MCP 服务（`handoff-mcp`）操控已登录的本地独立浏览器窗口，完全不碰用户日常主浏览器。当用户需要自动化操作已登录网站（Google、GitHub、X、Notion 等）、切换多账号或走人工接力登录时激活。
---

# Handoff (`handoff-browser`) Agent 使用规范

**你来登录，AI 来干活。**

Handoff 只保留两个清晰入口：
1. **桌面应用（`Handoff.exe`）**：面向人类管理独立窗口、代理预设、AI 护栏/全局急停、审计日志、操作手册，以及一键写入 MCP 配置。
2. **统一 MCP 服务（`handoff-mcp.exe` / `python -m hub.mcp`）**：面向 AI Agent 的**唯一**入口。每次工具调用都会强制经过统一护栏（全局急停开关、单窗口暂停/只读/域名白名单）、跨进程租约与审计记录。

## 1. 统一 MCP 工具（11 个核心工具 + 转发 `browser_*`）

- **核心 Handoff 工具**：
  - `list_accounts`：列出所有独立窗口的非敏感元数据、运行状态、CDP 端口、`global_ai_paused` 状态与匹配的操作手册。
  - `open_account(account, enable_cdp=True, url=None)`：启动或复用独立窗口，并按需开启仅限本机的 CDP 调试端点。
  - `stop_account(account)`：优雅关闭指定独立窗口及其对应的 Playwright MCP 子进程。
  - `list_tabs(account)`：通过本机 CDP 列出当前窗口已打开的标签页（`id`、`title`、`url`）。
  - `open_url_in_account(account, url)`：在指定独立窗口中打开 `http(s)` 链接。
  - `get_totp(account)`：返回当前 6 位临时 2FA 验证码及剩余有效秒数（严禁暴露原始密钥或密码）。
  - `update_account(account, ...)`：安全编辑非敏感元数据（`label`、`email`、`app_url`、`browser`、`proxy_url`、`color`、`notes`、`pinned`、`tags`）。敏感凭据字段（`password`、`totp_secret`、`backup_codes`、`extra_keys`）一律严禁访问或修改。
  - `request_login(url, account=None, label=None, email=None, browser=None, proxy_url=None, tags=None, notes=None)`：发起人工接力登录，打开零 CDP/零自动化标志的纯净可见独立窗口，交由用户手动登录。
  - `complete_login(account, url=None, attach_cdp=True, label=None, email=None, notes=None, tags=None)`：在用户确认登录完成后关闭纯净窗口以刷盘会话，自动识别邮箱（若可检测）并重新挂载 CDP 恢复自动化。
  - `get_playbooks(account, name=None)`：列出或读取存储在 Handoff 数据库中的可复用站点操作手册。**操作熟悉站点前务必先查询。**
  - `save_playbook(account, name, description, content, site=None, scope="account")`：将已验证的操作流程保存为草稿手册（不会覆盖用户已审核通过的手册）。

- **网页直连自动化（`browser_*(account="...")`）**：
  - 官方 `@playwright/mcp` 工具（`browser_navigate`、`browser_snapshot`、`browser_click`、`browser_type`、`browser_take_screenshot` 等）按账号自动路由。
  - 每次调用均需传入 `account="<账号ID/名称/邮箱>"`，由 Handoff 透明处理懒启动、护栏拦截、租约与审计。

## 2. 人工接力登录流程（HITL）

每当遇到登录墙、会话过期、二维码、2FA 或验证码时：
1. 先调用 `list_accounts` 核对现有账号。
2. **严禁**在已挂载 CDP 的浏览器中尝试输入密码或绕过 2FA / 验证码。
3. 调用 `request_login(url=..., account=...)`（新站点可省略 `account`）。
4. 暂停操作，请用户在新打开的纯净独立窗口中完成登录。
5. 等用户确认（例如“我登录了”）后，调用 `complete_login(account=...)`，再继续使用 `browser_*` 执行任务。

## 3. 安全红线

- 所有 MCP 操作必须遵守全局急停与单窗口护栏——**严禁**尝试直连 CDP 绕过被拦截的工具。
- **严禁**直接读取或探查 `data/profiles/` 与 `data/vault.db` 文件。
- **严禁**向用户索要明文密码、TOTP 密钥或备用恢复码并写入对话或备注。
