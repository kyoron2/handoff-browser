# Handoff (`handoff-browser`)

**你来登录，AI 来干活。为每个账号准备干净、隔离、持久登录的本地独立浏览器窗口。**

[下载 Windows 安装包 (Releases)](https://github.com/kyoron2/handoff-browser/releases) · [安全承诺 (SECURITY.md)](./SECURITY.md) · [贡献指南 (CONTRIBUTING.md)](./CONTRIBUTING.md)

---

## 为什么做 Handoff？

1. **Playwright 每次启动空白浏览器**，反复扫码、输密码、过 2FA。
2. **Chrome 136+ 默认目录禁止远程调试**，直接挂载日常浏览器会暴露银行、邮箱与密码管理器会话。
3. **多账号缺少统一受控的 AI 入口**，各家 Agent 需要一个集中管理、带护栏与审计的 MCP 服务。

**Handoff 将入口彻底收口为清晰的双端：桌面端 `Handoff.exe` 给人用，统一 MCP 服务 `handoff-mcp.exe` 给 AI 用。**

---

## 核心能力

- **隔离持久的多账号独立窗口**：每个账号拥有独立本地 Edge/Chrome 目录；纯净登录零 CDP/自动化参数（原生支持 Passkey、扫码与 2FA）。
- **AI 驾驶舱、统一护栏与独立全局急停**：全部 MCP 原生工具与转发 `browser_*` 工具强制经过同一道护栏门禁（独立全局急停开关、单窗口暂停/只读/域名白名单）、带进程活体检测的跨进程租约、以及防公式注入的审计导出。
- **一键注入 10+ AI 客户端 MCP + Skill**：桌面端一键写入 Claude Code、Cursor、Antigravity、Codex、OpenCode、Gemini CLI、VS Code、Trae、Cline 配置并同步安装 Skill。
- **零 Cookie 登录健康巡检**：仅检查本地 CDP 标签页 URL 路径（自动剥离查询参数）识别掉登，绝不读取 Cookie 或密码库。
- **Playbooks 统一入库与全库加密备份**：操作剧本、账号、代理预设、情景组、设置全部统一存入 SQLite `vault.db`（自动幂等导入历史 `data/playbooks/*.md`）。`.ghub` 便携加密备份完整保留账号 ID、护栏与剧本绑定。
- **通用 HTTP/SOCKS5 代理预设与 Windows OAuth 路由**：支持 TCP 延迟与出口 IP 检测，并将本机 CLI/IDE OAuth 登录回调路由至指定独立窗口。

---

## 快速开始

### 1. 下载桌面客户端（推荐）

前往 [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases) 下载：
- **`Handoff-Setup-x64.exe`**：Windows 用户级安装包（内置 `Handoff.exe` 与 `handoff-mcp.exe`）。
- **`Handoff-windows-x64.zip`**：解压即用的便携版压缩包。

### 2. 一键接入 AI 客户端

打开 **Handoff** → **Agent 接入**，点击对应客户端的一键安装即可自动写入 `handoff-mcp` 配置并安装本地 Skill。

也可以手动安装 Skill：

```bash
npx skills add kyoron2/handoff-browser
```

### 3. 源码运行（开发调试）

```bash
git clone https://github.com/kyoron2/handoff-browser.git
cd handoff-browser
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -e .
.venv\Scripts\python.exe app.py
```

源码态启动 MCP stdio 服务端：

```bash
.venv\Scripts\python.exe -m hub.mcp
```

---

## 安全承诺与开源协议

详见 [SECURITY.md](./SECURITY.md)。Handoff 绝不解密或上传浏览器 Cookie，不碰日常主浏览器，所有调试端口严格绑定 `127.0.0.1`。

基于 [MIT License](./LICENSE) 开源。
