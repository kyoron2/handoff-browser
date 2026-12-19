# Handoff (`handoff-browser`)

**你负责登录，AI 负责干活。为每个账号提供独立、持久化、随时可交给 AI Agent 调用的本地浏览器窗口。**

[English Documentation (README.md)](./README.md) · [下载 Windows 安装包 (Releases)](https://github.com/kyoron2/handoff-browser/releases) · [安全承诺 (SECURITY.md)](./SECURITY.md)

---

## 为什么做 Handoff？

在本地用 Claude Code、Cursor、Antigravity、Codex 等 AI 工具操作网页时，最折腾人的其实是这三件事：

1. **Playwright 每次都要重新下 Chrome，还不保存登录态** —— 每次让 AI 干活都是一个全新空白浏览器，密码、扫码、两步验证（2FA）每次都得重来一遍，根本形不成成熟顺手的工作流。
2. **Chrome 调试模式每次都要手动点「允许远程调试」** —— 不仅每次弹确认打断流程（Chrome 136+ 还封锁了默认目录远程调试），把主力浏览器直接挂给 AI，网银、私人邮箱和密码管理器也全暴露在外面。
3. **多账号没法隔离，也没法让 AI 随时按账号名调用** —— 工作号、开源号、B站、抖音、论坛来回切号容易串号，更做不到一句自然语言就让 AI 直接打开指定已登录账号去干活。

**Handoff 的思路很简单：你负责在纯净独立窗口里登录一次，登录态持久留在本地；之后想自己用就自己点开，想让 AI 干活就让 AI 按账号名直接接管。**

---

## 工作原理

```text
[1. 你来登录（纯净窗口）]          [2. 本地独立窗口目录]          [3. AI 随时接管（仅本机 MCP/CDP）]
官方登录添加账号 / handoff login  --->  data/profiles/<id>/  --->  一键接入 MCP + Skill / handoff mcp-server
登录阶段零调试参数，不吃风控          与主力浏览器彻底物理隔离        严格绑定 127.0.0.1 · 适配 10 款主流 AI 工具
```

---

## 核心能力

- **多账号物理隔离 & 持久化登录**：每个账号拥有独立的 Edge / Chrome 本地目录，登录阶段绝不附带调试参数，原生支持密码、扫码、Passkey 与两步验证。一次登录长期有效，绝不触碰主力浏览器。
- **一键接入 10 款 AI 客户端（统一 MCP + Skill）**：桌面端「Agent 接入」页点一下，即可自动写入 Claude Code、Cursor、Antigravity、Codex、OpenCode、Gemini CLI、VS Code、Trae、Cline / Roo 等工具的统一 MCP 配置并同步装好 Agent Skill——**配置一次，就能按账号名调用全部账号**。
- **Playbooks 操作手册（沉淀成熟工作流）**：跑通一次的网页操作可以保存为账号专属操作手册，下次 AI 直接照着成熟步骤执行，告别每次从头摸索。
- **单账号独立代理（HTTP / SOCKS5）**：每个账号可单独设置「跟随全局默认」「强制直连」或「独立 HTTP / SOCKS5 代理」，内置一键连通性与出口 IP/延迟检测，代理账号密码全链路脱敏。
- **Windows OAuth 链接选号路由**：本地 IDE / CLI 唤起网页授权登录时自动弹出选号浮窗，一键把授权回调送进指定账号的独立窗口；普通网页零延迟放行给日常浏览器。
- **内置加密库 & 实时两步验证码（2FA）**：可选在本地加密保存密码与 2FA 密钥（Windows 原生 DPAPI 加密），AI 遇到两步验证时通过 `get_totp` 只能拿到当前 6 位验证码，**绝不暴露明文密码、2FA 密钥或解密浏览器 Cookie**。

---

## 方案对比

| 核心能力 | **Handoff** (`handoff-browser`) | 直接用 `playwright-mcp` | 挂载主力 Chrome 调试 | 云端浏览器 SaaS |
| :--- | :---: | :---: | :---: | :---: |
| **100% 本地运行 & MIT 开源** | 支持 | 支持 | 支持 | 收费 SaaS |
| **持久化登录态（不用反复扫码/2FA）** | 支持 | 关掉即销毁 | 需绕过默认目录限制 | 付费 Context |
| **免手动点「允许调试」& 隔离主力浏览器** | 支持（独立窗口目录） | 支持 | 每次弹窗确认 + 暴露主力 Cookie | 支持 |
| **多账号自由切换 & AI 按名随时调用** | 支持（统一 MCP 服务端） | 单实例 | 单浏览器实例 | 需写 SDK |
| **单账号 HTTP/SOCKS5 代理 + 连通检测** | 内置 | 无 | 无 | 付费代理 |
| **Windows OAuth 选号 + Playbooks + 2FA** | 内置 | 无 | 无 | 无 |

---

## 快速开始

### 方式一：Windows 一键安装包（推荐）

无需配置 Python，直接前往 [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases) 下载：
- **`Handoff-Setup-x64.exe`**：标准安装程序，装完即可打开桌面端。
- **`Handoff-windows-x64.zip`**：绿色便携版，解压运行 `Handoff.exe`。

### 方式二：安装 CLI（Windows / macOS / Linux）

环境要求：**Python 3.10+**，本机已安装 **Microsoft Edge** 或 **Google Chrome**。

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

### 一行安装 Agent Skill

让 Claude Code、Cursor、Antigravity 或 Codex 自动学会调用 Handoff（桌面端点击「一键接入」时也会自动装好）：

```bash
npx skills add kyoron2/handoff-browser
```

### 常用 CLI 命令

```bash
# 1. 启动纯净独立窗口完成官方登录（零 CDP 参数，自动保存独立会话）
handoff login work

# 2. 查看所有账号、运行状态与活跃 CDP 端口
handoff ls

# 3. 打开独立窗口（普通模式 / App 模式 / 开启本地 CDP）
handoff up work
handoff up work --app
handoff up work --cdp

# 4. 启动统一 stdio MCP 服务端（配置一次，控制全部账号）
handoff mcp-server

# 5. 干净关闭运行中的独立窗口
handoff down work

# 6. 可选：Windows OAuth 链接选号路由
handoff router --status
handoff router --register

# 7. 启动原生桌面端
handoff ui
```

---

## 安全与进阶文档

- 查看 **[安全承诺 (`SECURITY.md`)](./SECURITY.md)** —— Handoff 绝不解密或读取浏览器 Cookie 与密码，绝不修改主力浏览器目录，所有调试端口严格仅监听 `127.0.0.1`。
- 如需进阶代理分流预设，可参考 **[FlClash 进阶代理分流指南 (`docs/advanced_flclash.md`)](./docs/advanced_flclash.md)**。

---

## 开源协议与社区友链

本项目基于 [MIT License](./LICENSE) 开源。

社区与友链：[LINUX DO](https://linux.do/) · [参与贡献 (CONTRIBUTING.md)](./CONTRIBUTING.md)
