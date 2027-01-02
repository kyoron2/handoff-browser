# Handoff (`handoff-browser`)

**你来登录，AI 来干活。为每个账号准备干净、隔离、持久登录的本地独立浏览器窗口。**

[下载 Windows 安装包 (Releases)](https://github.com/kyoron2/handoff-browser/releases) · [PyPI (`handoff-browser`)](https://pypi.org/project/handoff-browser/) · [安全承诺 (SECURITY.md)](./SECURITY.md)

---

## 为什么做 Handoff？

1. **Playwright 每次启动空白浏览器**，反复扫码、输密码、过 2FA。
2. **Chrome 136+ 默认目录禁止远程调试**，直接挂载日常浏览器会暴露银行、邮箱与密码管理器会话。
3. **多账号缺少统一受控的 AI 入口**，各家 Agent 需要一个集中管理、带护栏与审计的 MCP 服务。

**Handoff 以跨平台 CLI 为主力产品，并提供可选 Windows 原生桌面壳层；全部形态共享同一份本地数据目录（Windows 默认 `%LOCALAPPDATA%\Handoff\data`，含 `vault.db` 与 `profiles/`）：**
- **首选 · Handoff CLI（跨平台 · 零 GUI 依赖 · 含内置 `handoff web`）**：一行命令安装到用户级全局 `PATH`，覆盖账号管理、纯净登录接力、AI 护栏与统一 MCP 接入（提供免 Python 独立二进制包与 PyPI `handoff-browser` 双轨安装）。
- **可选 · Windows 桌面版（原生壳层）**：`Handoff.exe` + `handoff-mcp.exe`，在 CLI 同源数据之上额外提供独立 `pywebview` 窗口、系统托盘常驻/开机自启、Windows 默认浏览器 OAuth 路由选号浮窗。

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

### 首选：Handoff CLI（跨平台 · 含内置 `handoff web`）

安装后即可在**任意目录**直接执行全局 `handoff`，零桌面 GUI 依赖，默认数据目录自动落在系统标准用户目录（Windows `%LOCALAPPDATA%\Handoff\data`、macOS `~/Library/Application Support/Handoff/data`、Linux `~/.local/share/handoff/data`）。

#### 方式 1：一行网络安装（免 Python，自动校验 SHA256 并写入用户 PATH）

- **Windows（PowerShell）**：
  ```powershell
  irm https://raw.githubusercontent.com/kyoron2/handoff-browser/main/scripts/install.ps1 | iex
  ```
  - 安装到 `%LOCALAPPDATA%\Programs\HandoffCLI`（与桌面版隔离，免管理员权限），安装完当前窗口立即可用 `handoff`。
  - 卸载：`& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kyoron2/handoff-browser/main/scripts/install.ps1))) -Uninstall`（默认保留本地数据，加 `-PurgeData` 一并清空）。
  - 指定版本或离线包：支持 `-Version vX.Y.Z`、`-LocalArchive <zip路径>`。

- **macOS（Apple Silicon / Intel）与 Linux（x64）**：
  ```bash
  curl -fsSL https://raw.githubusercontent.com/kyoron2/handoff-browser/main/scripts/install.sh | sh
  ```
  - 安装到 `~/.local/share/handoff-cli` 并软链 `~/.local/bin/handoff`（支持 `--version vX.Y.Z`、`--local-archive <tar.gz路径>`、`--uninstall`、`--purge-data`）。

> 也可直接从 [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases) 手动下载对应压缩包（`handoff-cli-windows-x64.zip`、`handoff-cli-macos-arm64.tar.gz`、`handoff-cli-macos-x64.tar.gz`、`handoff-cli-linux-x64.tar.gz`）与统一校验文件 `SHA256SUMS.txt`。

#### 方式 2：PyPI 安装（已有 `uv` / `pipx` / Python 环境）

默认零桌面 GUI 依赖（不安装 `pywebview` / `pystray` / `Pillow`），所有命令均支持 `--json` 与 `--data-dir <path>`：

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

# 5. MCP 接入（Antigravity 一键写入；其他 AI 输出完整说明发给 AI 自动配置）
handoff install-mcp
handoff install-mcp antigravity
handoff install-mcp --prompt
handoff install-mcp --prompt --uvx

# 6. 启动本地 Web 控制台（零 pywebview 依赖，直接在系统浏览器中管理）
handoff web
```

---

### 可选：Windows 桌面版（原生壳层）

偏好双击安装图形界面的 Windows 用户，可前往 [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases) 下载：
- **`Handoff-Setup-x64.exe`**：Windows 用户级安装包（仅含 `Handoff.exe` 与 `handoff-mcp.exe`，保持精简，不改写 `PATH`）。
- **`Handoff-windows-x64.zip`**：解压即用的便携版压缩包。

相对 CLI（`handoff web`），桌面版额外提供 **3 项 Windows 原生壳层能力**：
1. 独立 `pywebview` 原生桌面窗口；
2. 系统托盘常驻与开机自启；
3. Windows 默认浏览器 OAuth 路由选号浮窗。

桌面版与 CLI **完全解耦、共享同一份 `%LOCALAPPDATA%\Handoff\data`**（`vault.db` + `profiles/`）；桌面版运行时，CLI 会自动通过本机 IPC 委托桌面端拉起窗口。打开 **Handoff** → **Agent 接入** 即可为 Antigravity 一键写入 `handoff-mcp` 配置，或复制「发给 AI 的配置说明」接入其他 AI。

---

### 开发者源码调试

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
