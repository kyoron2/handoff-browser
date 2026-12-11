# AGENTS.md — 开源协作与开发规范

本文件定义了在 `handoff-browser`（本地仓库目录 `google_account_hub`）中协作开发时必须遵守的工程规范、安全红线与验收标准。

---

## 1. 项目结构速览

| 目录 / 文件 | 职责说明 |
| :--- | :--- |
| `hub/` | Python 核心后端：本地加密存储（`store.py` / `dpapi.py`）、独立浏览器窗口管理与 CDP 桥接（`launcher.py` / `importer.py`）、本地 HTTP API（`server.py`）、CLI（`cli.py`）、统一 MCP stdio 服务与无状态多账号 Playwright 路由代理（`mcp_server.py` / `mcp_proxy.py`）、Windows OAuth 链接路由（`router.py`）、代理规则预设（`flclash.py`）与托盘（`tray.py`）。 |
| `web/` | 原生桌面窗口（WebView2）及浏览器前端静态资源（`index.html`、`styles.css`、`app.js`、`app.ico`、`favicon.svg`）。 |
| `tests/` | 自动化测试套件，包含核心后端与 API 测试（`test_hub.py`）及 MCP 协议、打包配置与发布工作流测试（`test_mcp_and_features.py`）。 |
| `skills/handoff/` | 面向 Claude Code、Cursor、Antigravity、Codex 等 AI Agent 生态的标准 Skill 定义与使用说明（`SKILL.md`）。 |

---

## 2. Git 提交与推送纪律

1. **提交信息格式（严格执行）**：
   - 格式：`<动作名词>[<模块名称>]:<具体修改事项>`
   - **动作名词**仅限英文：`feat`、`fix`、`refactor`、`docs`、`test`、`chore`。
   - **模块名称**与**具体修改事项**使用中文表述（常见技术专有名词如 `MCP`、`Agent`、`Skill`、`CDP`、`Playwright` 等可保留英文），且整条提交信息总长度 **≤ 50 字**。
   - 示例：`feat[账号总览]:新增置顶与标签筛选`
2. **只提交，不推送**：
   - 每次改动在通过全部测试与验收后，自行在本地执行 `git commit`。
   - **严禁擅自执行 `git push`**，仅在用户明确要求推送时才推送到远程仓库。
3. **提交前敏感文件核查**：
   - 提交前必须检查 `git status`（或 `git status --short`）。
   - **严禁提交** `data/`、`*.db`、`*.db-journal`、`*.ghub`、本地浏览器 `profiles/`、`.venv/`、`dist/`、`build/` 等敏感数据或运行产物。

---

## 3. 安全与数据兼容红线

1. **密钥与备份向后兼容**：
   - 绝不修改 `hub/dpapi.py` 中的 DPAPI entropy（`GoogleAccountHub::DPAPI::v1`）以及便携加密备份（`.ghub`）的加密格式与解密兼容性，确保老用户本地保险库和已有备份文件始终可正常读取。
2. **浏览器会话隔离底线**：
   - 绝不实现跨浏览器 Cookie 提取或 Cookie 注入功能。
   - 克隆本地浏览器配置时，绝不默认复制 `Login Data` 或 `Web Data` 等敏感凭证数据库。

---

## 4. Windows 开发与验收红线

1. **禁止触碰默认运行端口 `18420`**：
   - 严禁在 Agent 终端中启动、停止或重启监听 `18420` 端口的服务，避免干扰用户正在使用的桌面客户端实例。
2. **临时端口实测与清理**：
   - 所有 HTTP 接口与页面实测必须使用独立临时端口（如 `18429`），验证结束后**立即停止**临时进程并确认端口已释放。
3. **提交前必跑检查**：
   - 每次提交前必须全部通过以下命令：
     ```powershell
     .venv\Scripts\python.exe tests\test_hub.py
     .venv\Scripts\python.exe tests\test_mcp_and_features.py
     node --check web\app.js
     ```

---

## 5. 开源产品与界面文案规范

1. **面向开源用户的人话表达**：
   - 界面文案与文档应清晰直白、贴近真实使用场景，不堆砌底层加密算法或内部实现术语。
2. **统一核心概念称呼**：
   - 统一称为「**独立窗口**」，不称为「沙盒」（避免与恶意链接安全沙盒混淆）。
3. **代理配置层级**：
   - 优先展示通用代理（HTTP / SOCKS5）能力；FlClash / Mihomo 规则生成仅作为高级预设提供，不喧宾夺主。
