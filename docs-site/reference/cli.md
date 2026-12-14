# CLI 命令参考

Handoff Browser 提供完整的命令行工具 `handoff`（Windows 独立打包版可直接使用 `Handoff.exe <子命令>`）。

所有指定目标账号（`<target>`）的命令均支持传入**账号 ID**、**显示别名（Label）**、**绑定邮箱**或**唯一前缀**。

## 命令总览

| 子命令 | 用途 |
| :--- | :--- |
| `handoff ls` | 列出所有独立窗口账号、实时状态、CDP 端口与脱敏代理 |
| `handoff login` | 启动纯净独立窗口完成官方登录（零 CDP 参数） |
| `handoff up` | 启动或复用指定账号的独立窗口 |
| `handoff down` | 干净关闭运行中的独立窗口 |
| `handoff cdp` | 确保账号开启本机 CDP 并输出 HTTP / WebSocket 端点 |
| `handoff mcp` | 生成单账号的 MCP / Playwright 接入配置片段 |
| `handoff mcp-server` | 启动统一 stdio MCP 服务端（支持全部账号与 Playwright 路由） |
| `handoff import` | 扫描或非破坏性克隆本机 Edge / Chrome 配置文件 |
| `handoff proxy flclash` | 生成可选的 FlClash / Mihomo 固定节点分流规则 |
| `handoff router` | 管理 Windows OAuth 默认浏览器选号路由与规则 |
| `handoff ui` | 启动本地 Web UI 与系统托盘桌面端 |

---

## `handoff ls`

列出所有已保存的账号、分层（`hot` / `cold`）、浏览器内核、实时运行状态、活跃 CDP 端口及脱敏后的代理配置。

```bash
handoff ls [--json]
```

| 参数 | 说明 |
| :--- | :--- |
| `--json` | 以标准 JSON 数组格式输出，便于脚本解析 |

---

## `handoff login`

以**零 CDP 参数**启动一个全新的纯净独立窗口供你手动登录，登录完成后自动识别并保存（也可在终端按 `Enter` 手动确认，按 `Ctrl+C` 取消并清理临时目录）。

```bash
handoff login [label] [--browser {edge,chrome}] [--proxy PROXY] [--tier {hot,cold}]
```

| 参数 | 说明 |
| :--- | :--- |
| `label` | 可选，账号的友好显示别名（不填时自动取识别到的名称或邮箱前缀） |
| `--browser` | 指定浏览器内核：`edge` 或 `chrome`（默认沿用常规设置） |
| `--proxy` | 为该账号指定代理 URL（如 `http://127.0.0.1:7890`）或 `direct`（强制直连） |
| `--tier` | 指定分层：`hot`（热窗口）或 `cold`（冷备） |

---

## `handoff up`

启动或复用指定账号的独立窗口。

```bash
handoff up <target> [--cdp] [--app]
```

| 参数 | 说明 |
| :--- | :--- |
| `target` | 必填，账号 ID、别名或邮箱 |
| `--cdp` | 开启仅监听本机 `127.0.0.1` 的 CDP 远程调试，并输出 HTTP / WS 端点 |
| `--app` | 以无地址栏的专注 App 窗口模式启动 |

---

## `handoff down`

干净关闭指定账号正在运行的独立窗口进程。

```bash
handoff down <target>
```

| 参数 | 说明 |
| :--- | :--- |
| `target` | 必填，账号 ID、别名或邮箱 |

---

## `handoff cdp`

确保指定账号已以本机 CDP 模式运行，并在标准输出打印其调试地址（便于直接配合脚本或管道使用）。

```bash
handoff cdp <target> [--ws]
```

| 参数 | 说明 |
| :--- | :--- |
| `target` | 必填，账号 ID、别名或邮箱 |
| `--ws` | 输出 WebSocket 调试地址（`ws://127.0.0.1:<port>/devtools/browser/...`），默认输出 HTTP 地址 |

---

## `handoff mcp`

确保指定账号开启本机 CDP，并打印对应客户端的单账号接入配置片段。

```bash
handoff mcp <target> [--client {playwright-mcp,chrome-devtools-mcp,claude-code,playwright-py,all}]
```

| 参数 | 说明 |
| :--- | :--- |
| `target` | 必填，账号 ID、别名或邮箱 |
| `--client` | 目标格式，默认 `playwright-mcp`；可选 `chrome-devtools-mcp`、`claude-code`、`playwright-py` 或 `all` |

---

## `handoff mcp-server`

运行统一 stdio MCP（JSON-RPC 2.0）服务端，供 Claude Code、Cursor、Antigravity、Codex 等客户端通过标准输入输出接入。详见[统一 MCP 服务端](/mcp/overview)。

```bash
handoff mcp-server
```

---

## `handoff import`

扫描本机已有的 Edge / Chrome 配置文件，或将指定配置文件非破坏性克隆为一个新的独立窗口（默认跳过 `Login Data`、`Web Data` 与 `Account Web Data`）。

```bash
# 扫描本机配置文件
handoff import --scan [--json]

# 克隆指定配置文件
handoff import --browser {edge,chrome} --profile PROFILE [--label LABEL] [--email EMAIL] [--tier {hot,cold}] [--proxy PROXY]
```

| 参数 | 说明 |
| :--- | :--- |
| `--scan` | 扫描并列出本机 Edge / Chrome 配置文件（未传 `--browser` 和 `--profile` 时默认执行扫描） |
| `--json` | 与 `--scan` 搭配，以 JSON 格式输出扫描结果 |
| `--browser` | 源浏览器：`edge` 或 `chrome` |
| `--profile` | 源配置文件夹名称（例如 `Default`、`Profile 1`） |
| `--label` | 克隆后的友好别名 |
| `--email` | 可选，手动覆盖识别出的邮箱 |
| `--tier` | 分层：`hot` 或 `cold`（默认 `cold`） |
| `--proxy` | 可选，代理 URL 或 `direct` |

---

## `handoff proxy flclash`

生成可选的 FlClash / Mihomo 固定节点分流规则。详见 [FlClash / Mihomo 高级预设](/guide/proxy-flclash)。

```bash
handoff proxy flclash [--format {js,yaml}]
```

| 参数 | 说明 |
| :--- | :--- |
| `--format` | 输出格式：`js`（JavaScript 覆写脚本，默认）或 `yaml`（分流规则片段） |

---

## `handoff router`

管理 Windows 当前用户（`HKCU`）OAuth 默认浏览器选号路由与 URL 拦截规则。详见 [Windows OAuth 选号路由](/guide/oauth-router)。

```bash
handoff router [--status | --register | --unregister | --test | --add PATTERN... | --remove PATTERN... | --set PATTERN... | --reset-patterns] [--fallback {edge,chrome}] [--open-settings] [--json]
```

| 参数 | 说明 |
| :--- | :--- |
| `--status` | 查看注册状态、日常放行浏览器与全部拦截规则 |
| `--register` | 在 `HKCU` 注册为 Windows 可选浏览器 |
| `--open-settings` | 与 `--register` 搭配，注册后自动打开 Windows 默认应用设置页 |
| `--unregister` | 移除 `HKCU` 浏览器注册项 |
| `--test` | 立即弹出一个测试用的选号浮窗 |
| `--add PATTERN ...` | 追加一条或多条 URL 匹配规则（自动去重，不区分大小写） |
| `--remove PATTERN ...` | 删除一条或多条指定规则 |
| `--set PATTERN ...` | 用给定列表整体替换全部拦截规则 |
| `--reset-patterns` | 将拦截规则重置为默认值 |
| `--fallback {edge,chrome}` | 设置未命中规则时的日常放行浏览器 |
| `--json` | 以 JSON 格式输出执行结果 |

---

## `handoff ui`

启动本地桌面端服务与系统托盘界面。

```bash
handoff ui [--port PORT] [--no-browser] [--no-tray]
```

| 参数 | 说明 |
| :--- | :--- |
| `--port` | 本地服务监听端口（默认 `18420`，严格仅绑定 `127.0.0.1`） |
| `--no-browser` | 启动服务但不自动打开浏览器或桌面窗口 |
| `--no-tray` | 前台运行，不启用系统托盘图标 |
