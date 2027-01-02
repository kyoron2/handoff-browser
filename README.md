# Handoff (`handoff-browser`)

**你来登录，AI 来干活。为每个账号准备干净、隔离、持久登录的本地独立浏览器窗口。**

[下载 Windows 安装包 (Releases)](https://github.com/kyoron2/handoff-browser/releases) · [PyPI (`handoff-browser`)](https://pypi.org/project/handoff-browser/) · [安全承诺 (SECURITY.md)](./SECURITY.md)

---

## 为什么做 Handoff？

1. **Playwright 每次启动空白浏览器**，反复扫码、输密码、过 2FA。
2. **Chrome 136+ 默认目录禁止远程调试**，直接挂载日常浏览器会暴露银行、邮箱与密码管理器会话。
3. **多账号缺少统一受控的 AI 入口**，各家 Agent 需要一个集中管理、带护栏与审计的 MCP 服务。

**Handoff 提供清晰的多形态分发，且全部共享同一份本地 `vault.db` 与 `profiles/`：**
- **Windows 桌面端安装包**：`Handoff.exe`（图形界面）+ `handoff-mcp.exe`（统一 MCP 服务端）。
- **免环境独立 CLI 二进制包（GitHub Releases）**：自带 Python 运行时、`--onedir` 秒开（含 `handoff` + 内置 `web/` 控制台 + `handoff mcp`），支持 Windows x64 / macOS (arm64 & x64) / Linux x64，无需安装 Python 或 `uv`。
- **PyPI 独立 CLI 包（`handoff-browser`）**：零桌面 GUI 依赖，适合已有 Python / `uv` / `pipx` 环境的开发者。

---

## 核心能力

- **隔离持久的多账号独立窗口**：每个账号拥有独立本地 Edge/Chrome 目录；纯净登录零 CDP/自动化参数（原生支持 Passkey、扫码与 2FA）。
- **AI 驾驶舱、统一护栏与独立全局急停**：全部 MCP 原生工具与转发 `browser_*` 工具强制经过同一道护栏门禁（独立全局急停开关、单窗口暂停/只读/域名白名单）、带进程活体检测的跨进程租约、以及防公式注入的审计导出；护栏开关仅允许人工在桌面端或本地终端 `handoff guard` 调整。
- **简洁可靠的 MCP 接入**：已实测的 **Antigravity** 支持桌面端 / `handoff install-mcp antigravity` 一键写入；其余任意支持标准 MCP 的 AI 客户端（Claude Code、Cursor、Codex、VS Code、OpenCode 等）均可通过桌面端或 `handoff install-mcp --prompt` 一键复制完整「项目说明 + 本机启动命令 + 功能说明」发给 AI，让 AI 自动完成配置（使用规矩已原生内嵌于 MCP 协议 `instructions`，无需额外安装 Skill）。
- **零 Cookie 登录健康巡检**：仅检查本地 CDP 标签页 URL 路径（自动剥离查询参数）识别掉登，绝不读取 Cookie 或密码库。
- **Playbooks 统一入库与全库加密备份**：操作剧本、账号、代理预设、情景组、设置全部统一存入 SQLite `vault.db`（自动幂等导入历史 `data/playbooks/*.md`）。`.ghub` 便携加密备份完整保留账号 ID、护栏与剧本绑定。
- **通用 HTTP/SOCKS5 代理预设与 Windows OAuth 路由**：支持 TCP 延迟与出口 IP 检测，并将本机 CLI/IDE OAuth 登录回调路由至指定独立窗口。

---

## 快速开始

### 方式 A：Windows 桌面端安装包（开箱即用）

前往 [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases) 下载：
- **`Handoff-Setup-x64.exe`**：Windows 用户级安装包（内置 `Handoff.exe` 与 `handoff-mcp.exe`）。
- **`Handoff-windows-x64.zip`**：解压即用的便携版压缩包。

打开 **Handoff** → **Agent 接入**：Antigravity 可点击一键接入自动写入 `handoff-mcp` 配置；其他 AI 客户端直接复制「发给 AI 的配置说明」发给 AI 即可。

### 方式 B：免环境独立 CLI 二进制包（GitHub Releases · 开箱即用，无需 Python）

前往 [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases) 下载对应平台的独立 CLI 压缩包（与桌面端共享数据目录，且可配合 winget / Scoop / Homebrew 托管 PATH）：
- **Windows x64**：`handoff-cli-windows-x64.zip`（解压后将目录加入 PATH，直接运行 `handoff`）
- **macOS (Apple Silicon / Intel)**：`handoff-cli-macos-arm64.tar.gz` / `handoff-cli-macos-x64.tar.gz`
- **Linux x64**：`handoff-cli-linux-x64.tar.gz`
- 统一校验文件：`SHA256SUMS.txt`

> 独立二进制已内置完整 Python 运行时与前端 `web/` 资源：直接支持 `handoff ls`、`handoff web` 与 `handoff mcp`（运行 `handoff install-mcp` 时会自动将 AI 客户端配置指向 `<绝对路径>/handoff mcp`）。

### 方式 C：PyPI 独立 CLI（已有 Python / `uv` / `pipx` 环境）

默认安装零桌面 GUI 依赖（不安装 `pywebview` / `pystray` / `Pillow`），所有命令均支持 `--json` 与 `--data-dir <path>`：

```bash
# 推荐：使用 uv 或 pipx 全局安装独立 CLI
uv tool install handoff-browser
# 或
pipx install handoff-browser
# 或直接 pip 安装
pip install handoff-browser

# 免安装临时体验（uvx）
uvx --from handoff-browser handoff doctor
```

> 如需通过 Python 环境直接拉起原生桌面窗口壳层，可按需安装可选依赖：`pip install "handoff-browser[desktop]"`，或直接使用零 GUI 依赖的浏览器控制台 `handoff web`。

#### CLI 常用命令速览

```bash
# 1. 环境体检与查看账号清单
handoff doctor
handoff ls

# 2. 引导纯净零 CDP 登录（扫码 / 密码 / Passkey / 2FA 完成后回车自动接管）
handoff login --label "Work GitHub" --url https://github.com/login

# 3. 启动独立窗口（默认开启本地 127.0.0.1 CDP）
handoff open "Work GitHub"

# 4. 终端控制 AI 护栏（全局急停 / 单窗口只读 / 域名白名单）
handoff guard status
handoff guard set "Work GitHub" --readonly on --domains "github.com,*.github.com"
handoff guard pause
handoff guard resume

# 5. MCP 接入（仅 Antigravity 一键写入；其他 AI 输出完整说明发给 AI 自动配置）
handoff install-mcp
handoff install-mcp antigravity
handoff install-mcp --prompt
handoff install-mcp --prompt --uvx

# 6. 启动本地 Web 控制台（零 pywebview 依赖，直接在系统浏览器中管理）
handoff web
```

### 源码运行（开发调试）

```bash
git clone https://github.com/kyoron2/handoff-browser.git
cd handoff-browser
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -e ".[desktop]"

# 启动桌面端 / CLI / MCP stdio
.venv\Scripts\python.exe app.py
.venv\Scripts\python.exe -m hub.cli --help
.venv\Scripts\python.exe -m hub.mcp
```

---

## 安全承诺与开源协议

详见 [SECURITY.md](./SECURITY.md)。Handoff 绝不解密或上传浏览器 Cookie，不碰日常主浏览器，所有调试端口严格绑定 `127.0.0.1`。

基于 [MIT License](./LICENSE) 开源。
