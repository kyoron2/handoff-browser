# AGENTS.md — 开源协作与开发规范

本文件定义了在 `handoff-browser`（本地仓库目录 `google_account_hub`）中协作开发时必须遵守的工程规范、安全红线与验收标准。

---

## 1. 项目结构速览（垂直业务模块化 4 层架构）

| 目录 / 文件 | 职责说明 |
| :--- | :--- |
| `hub/core/` | 公共底座：路径配置与静态目录解析（`config.py`）、轻量依赖容器 `AppContext`（`context.py`，零 FastAPI/Uvicorn 顶层导入）、SQLAlchemy 2.x 数据库与幂等迁移（`database.py`）、DPAPI/`.ghub`/TOTP/剪贴板（`crypto.py`）、统一业务异常（`errors.py`）、FastAPI 应用工厂与 Token 鉴权（`app_factory.py`）。 |
| `hub/accounts/` | 账号模块：ORM（`Account`/`ProxyProfile`/`WorkspaceSet`/`RecentLaunch`）、Pydantic Schema、业务逻辑（`service.py`）与 HTTP 路由（`router.py`）。 |
| `hub/browser/` | 浏览器运行态模块：基于 `psutil` + `httpx` 的驱动（`driver.py`）、通用代理校验与探测（`proxy.py`）、窗口启停与 localhost IPC 委托服务（`service.py`）、HTTP 路由（`router.py`）。 |
| `hub/ai/` | AI 治理与手册模块：ORM（`AuditLog`/`AILease`/`Playbook`）、独立全局急停/护栏/带 `holder_pid` 租约/审计（`guard_service.py`）、SQLite Playbooks 与旧 `.md` 迁移（`playbook_service.py`）、HTTP 路由（`router.py`）。 |
| `hub/system/` | 系统模块：`Setting` 表、Windows 注册表/自启（`win_os.py`）、自更新（`updater.py`）、全库加密备份与云同步（`backup.py`）、设置/`sqlite3.backup` 迁移/诊断（`service.py`）、HTTP 路由（`router.py`）。 |
| `hub/mcp/` | 唯一 AI 入口（官方 `mcp` 2.x SDK）：`playwright_pool.py`、一键客户端配置注入与跨平台探测（`installer.py`）、统一门禁服务端（`server.py`）、原生工具分发（`core_tools.py`）与入口（`__main__.py`，打包为 `handoff-mcp.exe` / PyPI `handoff-mcp`）。 |
| `hub/cli/` | 跨平台独立 CLI 模块（PyPI `handoff` 入口，零桌面 GUI 依赖）：`__init__.py`、`__main__.py`、`parser.py`、`output.py`、`commands_accounts.py`、`commands_resources.py`、`commands_governance.py`、`commands_system.py`，与桌面端共享 `vault.db` 与 `profiles/`。 |
| `hub/desktop/` | 桌面壳层（依赖可选 `[desktop]` extra）：`main.py`（Uvicorn + pywebview，缺省依赖时友好降级提示）、`tray.py`（系统托盘）、`router_picker.py`（OAuth 路由弹窗）。 |
| `web/` | 桌面窗口与 `handoff web` 共用的前端静态资源（`index.html`、`partials/`、`js/`、`css/`、`i18n.js`，在 PyPI wheel 中自动映射为 `hub._web`）。 |
| `tests/` | 自动化测试套件（`test_hub.py`、`test_mcp_and_features.py`、`test_cli_and_pypi.py`，使用 FastAPI `TestClient` 与 CLI/打包验证）。 |

---

## 2. Git 提交与推送纪律

1. **提交信息格式**：`<动作名词>[<模块名称>]:<具体修改事项>`（动作名词仅限 `feat`/`fix`/`refactor`/`docs`/`test`/`chore`，整条 ≤ 50 字）。
2. **只提交，不推送**：通过全部验证后本地 `git commit`，严禁擅自 `git push`。
3. **敏感文件核查**：严禁提交 `data/`、`*.db`、`*.db-journal`、`*.ghub`、`profiles/`、`.venv/`、`dist/`、`build/`。

---

## 3. 安全与数据兼容红线

1. **密钥与备份向后兼容**：绝不修改 `hub/core/crypto.py` 中的 DPAPI entropy（`GoogleAccountHub::DPAPI::v1`）以及便携备份（`.ghub`）加密格式（`GoogleAccountHub::Portable::v1`）。
2. **浏览器会话隔离底线**：绝不实现 Cookie 提取或注入，绝不复制 `Login Data` / `Web Data`。
3. **AI 护栏统一门禁**：所有 MCP 原生工具与转发 `browser_*` 工具必须经过 `hub/ai/guard_service.py` 校验护栏、租约与审计；护栏仅允许人工通过桌面端或本地终端 `handoff guard` 修改。

---

## 4. Windows 开发与验收红线

1. **禁止触碰默认端口 `18420`**：实测统一使用独立临时端口（如 `18429`），结束后立即释放。
2. **提交前必跑检查**：
   ```powershell
   .venv\Scripts\python.exe tests\test_hub.py
   .venv\Scripts\python.exe tests\test_mcp_and_features.py
   .venv\Scripts\python.exe tests\test_cli_and_pypi.py
   node --check web\app.js
   ```

---

## 5. 文案与分发规范

- 统一称呼「**独立窗口**」，面向用户清晰直白；
- 产品采用清晰的**多形态分发**（全部共享 `vault.db` 与 `profiles/`）：
  1. **Windows 桌面端安装包**（`Handoff-Setup-x64.exe` / 便携 zip）：保持精简干净，仅保留 `Handoff.exe` + `handoff-mcp.exe`，绝不向 Windows 安装包塞回旧版 `handoff-cli.exe` 或独立 Skill；
  2. **免环境独立 CLI 二进制包**（GitHub Releases：`handoff-cli-{windows-x64.zip,macos-arm64.tar.gz,macos-x64.tar.gz,linux-x64.tar.gz}`，由 `installer/HandoffCLI.spec` + `installer/build_cli.py` 构建）：`--onedir` 自带 Python 运行时、零桌面 GUI 依赖、内置 `web/`，单二进制同时承接 CLI 与 `handoff mcp`；
  3. **PyPI 跨平台独立 CLI / MCP 包**（`handoff-browser`，提供 `handoff` 与 `handoff-mcp` 命令）：零桌面 GUI 依赖（`pywebview`/`pystray`/`Pillow` 归入可选 `[desktop]` extra）；
- AI 使用规矩原生内嵌于 `Server(instructions=...)`，不再对外提供独立 SDK 或额外 Skill。
