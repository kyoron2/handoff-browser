# Handoff (`handoff-browser`)

**你负责登录，Agent 负责干活。为每个账号提供独立、持久化、可随时交接给 AI Agent 的本地独立窗口。**

[English Documentation (README.md)](./README.md) · [安全承诺 (SECURITY.md)](./SECURITY.md) · [进阶代理指南 (FlClash)](./docs/advanced_flclash.md)

---

## 为什么需要 Handoff？（Chrome 136+ 与 DBSC 时代）

在本地使用 AI 编程与浏览器 Agent（Claude Code、Cursor、Antigravity、Playwright MCP、Chrome DevTools MCP）时，几乎立刻会撞上三堵墙：

1. **Chrome 136+ 禁止在默认用户目录开启远程调试** —— 直接给主力浏览器加 CDP 参数会报错：
   > `DevTools remote debugging requires a non-default data directory`
   即使绕过，把主力浏览器挂载给 Agent 也会把网银、工作后台等全部个人 Cookie 暴露出去。
2. **自动化环境直接登录极易被风控拦截** —— Google、GitHub、X、Notion 等平台会对挂载 CDP 或无头浏览器的登录流提示 *"此浏览器或应用可能不安全"*，且 Google DBSC（设备绑定会话凭据）会将登录态绑定到本机硬件。
3. **临时 `--isolated` 会话用完即焚** —— 每次重启 Agent 都要重新输入密码、过 2FA / Passkey，效率极低且易触发风控。

---

## 工作原理

```text
[1. 你来登录（纯净浏览器）]         [2. 本地独立窗口目录]          [3. Agent 接管（仅本机 CDP/MCP）]
handoff login work         --->    data/profiles/<id>/    --->   handoff up work --cdp / handoff mcp-server
登录阶段零 CDP 参数                与主力浏览器彻底物理隔离        严格绑定 127.0.0.1 · 适配任意 MCP 客户端
```

1. **纯净人工官方登录（HITL）**：`handoff login` 启动独立 `--user-data-dir` 的 Edge/Chrome 独立窗口，**登录阶段绝不附带 `--remote-debugging-port`**。原生支持密码、Passkey 与手机确认（适用于 Google、GitHub、X、Notion 或任意网站）。
2. **零依赖统一 MCP 服务端（`handoff mcp-server`）**：在 Claude Code、Cursor 或 Antigravity 中**一键配置一次**（桌面端同步安装 Agent Skill），即可按账号名列出账号、按需开启/关闭独立窗口、查看标签页、执行网页自动化交互并获取实时 6 位 2FA 动态码（绝不暴露明文密码或密钥）。
3. **原生桌面端 + CLI 双形态**：终端使用 `handoff` 命令，或直接启动基于 `pywebview` 的原生桌面端（系统托盘、关窗最小化），支持一键写入 MCP 配置、单账号 HTTP/SOCKS5 代理配置与 Windows OAuth 默认浏览器选号路由（`handoff router`）。

---

## 方案对比

| 核心能力 | **Handoff** (`handoff-browser`) | `chrome-devtools-mcp --autoConnect` | `playwright-mcp --isolated` | Browserbase (云端) |
| :--- | :---: | :---: | :---: | :---: |
| **100% 本地运行 & MIT 开源** | 支持 | 支持 | 支持 | 云端 SaaS |
| **彻底隔离主力浏览器 Cookie** | 支持（独立 `--user-data-dir`） | 不支持（挂载主力浏览器） | 支持 | 支持 |
| **兼容 Chrome 136+ & DBSC 登录** | 支持（登录阶段零 CDP） | 需手动折腾 | 不支持（全程自动化启动） | 远程实时接管 |
| **多账号持久化独立会话** | 支持（Hot / Cold 分层） | 单浏览器实例 | 不支持（关闭即销毁） | 付费 Context |
| **统一多账号 MCP 服务端** | 支持（`handoff mcp-server`） | 单目标 | 单目标 | SDK / API |
| **本地密钥库 + 实时 2FA + OAuth 路由** | 内置 | 无 | 无 | 无 |

---

## 快速开始

### 安装 CLI（`handoff`）

环境要求：Windows / macOS / Linux、**Python 3.10+**，本机已安装 **Microsoft Edge** 或 **Google Chrome**。

```bash
# 推荐通过 uv 直接从 GitHub 安装
uv tool install git+https://github.com/kyoron2/handoff-browser.git

# 或从源码本地安装（开发推荐）
git clone https://github.com/kyoron2/handoff-browser.git
cd handoff-browser
python -m venv .venv
.\.venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -e . --no-build-isolation --no-deps
```

> **Windows 独立安装包**：无需配置 Python，直接从 [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases) 下载 `Handoff-Setup-x64.exe` 安装包或 `Handoff-windows-x64.zip` 便携版。

### 一行安装 Agent Skill

让 Claude Code、Cursor、Antigravity 或 Codex 自动学会调用 Handoff：

```bash
# 从当前本地仓库直接安装（立即可用）
npx skills add .

# 或从 GitHub 安装（仓库公开后）
npx skills add kyoron2/handoff-browser
```

（Skill 定义位于 [`skills/handoff/SKILL.md`](./skills/handoff/SKILL.md)。）

### 常用 CLI 命令

```bash
# 1. 启动纯净独立窗口完成官方登录（零 CDP 参数，自动识别保存）
handoff login work

# 2. 查看所有账号、运行状态与活跃 CDP 端口
handoff ls

# 3. 打开隔离窗口（普通模式 / App 模式 / 开启本地 CDP 桥接）
handoff up work
handoff up work --app
handoff up work --cdp

# 4. 获取或启动该账号的 CDP 端点（http://127.0.0.1:<port> 或 ws://...）
handoff cdp work
handoff cdp work --ws

# 5. 启动统一 stdio MCP 服务端（配置一次，控制全部账号）
handoff mcp-server

# 6. 或生成单账号 MCP / Playwright 接入片段
handoff mcp work --client claude-code
handoff mcp work --client playwright-mcp
handoff mcp work --client chrome-devtools-mcp
handoff mcp work --client playwright-py

# 7. 干净关闭运行中的隔离窗口
handoff down work

# 8. 可选：Windows OAuth 默认浏览器路由（本地软件 127.0.0.1 授权回调自动弹出选号浮窗）
handoff router --status
handoff router --register

# 9. 启动原生桌面端
handoff ui
```

> **Windows 独立 `.exe` 安装包**：可在本地执行 `python build_exe.py` 打包，或直接从 GitHub Releases 下载 `Handoff-windows-x64.zip`。

---

## 安全与进阶文档

- 查看 **[安全承诺 (`SECURITY.md`)](./SECURITY.md)** —— Handoff 绝不解密或窃取浏览器 Cookie 与密码，绝不修改主力浏览器目录，所有调试端口严格仅监听 `127.0.0.1`。
- 需要为不同账号锁定不同国家/出口节点？查看可选的 **[FlClash 进阶代理分流指南 (`docs/advanced_flclash.md`)](./docs/advanced_flclash.md)**。

---

## 开源协议与社区友链

本项目基于 [MIT License](./LICENSE) 开源。

社区与友链：[LINUX DO](https://linux.do/) · [参与贡献 (CONTRIBUTING.md)](./CONTRIBUTING.md)
