# 快速开始

**你负责登录，Agent 负责干活。**

Handoff Browser 为你的每个账号提供彻底隔离、长期保留登录态的本地浏览器**独立窗口**。只需 3 分钟，就能完成安装、登录第一个账号并接入 AI Agent。

## 环境要求

- **操作系统**：Windows 10/11（完整支持桌面端、托盘与 OAuth 选号路由）、macOS 或 Linux（CLI 与 MCP 服务）
- **浏览器**：本机已安装 **Microsoft Edge** 或 **Google Chrome**
- **Python**：源码安装或运行 CLI 需要 **Python 3.10+**（Windows 独立安装包无需安装 Python）

## 第一步：安装 Handoff Browser

### 方式 A：Windows 独立安装包（推荐桌面用户）

无需配置 Python 环境，直接下载即用：

1. 前往 [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases) 下载最新的 `Handoff-windows-x64.zip`。
2. 解压到任意目录（建议不要放在临时目录，以便长期保存本地数据）。
3. 双击运行 `Handoff.exe`，即可打开原生桌面端并在系统托盘常驻。

::: tip 提示
Windows 打包版 `Handoff.exe` 同时支持命令行子命令（例如 `Handoff.exe mcp-server`）。在桌面端「Agent 接入」面板中，点击一键复制即可自动填入本机可执行文件的完整路径。
:::

### 方式 B：从源码安装（推荐开发者 / CLI 用户）

适合需要完整 `handoff` 命令行工具，或在 macOS / Linux 下使用的用户：

```bash
git clone https://github.com/kyoron2/handoff-browser.git
cd handoff-browser
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate

pip install -e . --no-build-isolation --no-deps
```

安装完成后，运行 `handoff ls` 验证命令行可用。

::: info 关于 `uv` 安装
待 `handoff-browser` 正式发布至 PyPI 后，也将支持通过 `uv` 一行安装或免安装运行：

```bash
uv tool install handoff-browser
# 或免安装临时运行
uvx --from handoff-browser handoff ls
```
:::

## 第二步：登录第一个账号

使用**纯净官方登录**为账号创建一个独立窗口。登录过程中不会开启任何调试接口，确保顺利通过密码、Passkey 与手机二次验证：

```bash
handoff login work
```

1. 系统会自动弹出一个全新的 Edge/Chrome 独立窗口。
2. 在窗口中像平常一样登录你的 Google、GitHub、Notion 或其他常用网站。
3. 登录完成后，Handoff 会自动识别并保存该账号；你也可以在终端按 `Enter` 手动确认保存。

> 如果你使用桌面端，点击右上角「**添加账号**」→「**纯净官方登录**」即可完成相同操作。不想重新登录？也可以看看[本地非破坏性克隆](/guide/accounts-and-clone)。

## 第三步：验证并交接给 AI Agent

### 1. 查看账号状态

```bash
handoff ls
```

你会看到刚才保存的 `work` 账号、所属浏览器、运行状态与代理配置。

### 2. 开启带本地调试能力的独立窗口

```bash
handoff up work --cdp
```

命令会启动该账号的独立窗口，并输出仅监听本机 `127.0.0.1` 的 CDP 地址。此时你可以关闭窗口，或者直接进入下一步接入 AI Agent。

### 3. 一键接入主流 AI Agent（推荐）

只需在 Claude Code、Cursor、Antigravity 或 Codex 中配置一次统一 MCP 服务 `handoff mcp-server`，Agent 就能按账号名自动打开对应的独立窗口并操作网页：

```bash
# 以 Claude Code 为例
claude mcp add handoff -- handoff mcp-server
```

配置完成后，直接对 Agent 说：

> “帮我用 `work` 账号打开 Gmail，看看今天有没有未读的重要邮件。”

Agent 会自动唤起 `work` 的独立窗口、复用已保存的登录态并开始工作，全程不会碰你的主力浏览器。

## 下一步

- 了解为什么不能直接连接主力浏览器：[独立窗口与 Chrome 136+ 背景](/guide/isolated-window)
- 配置不同 AI 客户端的 MCP 接入：[统一 MCP 服务端配置](/mcp/overview)
- 为不同账号配置独立网络出口：[通用代理配置](/guide/proxy)
- 查看完整命令清单：[CLI 命令参考](/reference/cli)
