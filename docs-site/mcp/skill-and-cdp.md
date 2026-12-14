# Agent Skill 与单账号 CDP 接入

除了配置[统一 MCP 服务端](/mcp/overview)，Handoff Browser 还提供两项配套能力：

1. **官方 Agent Skill**：一行命令教会你的 AI 编程助手何时以及如何规范调用 Handoff。
2. **单账号 CDP 桥接**：适合只需要把单个独立窗口接到自定义 Playwright 脚本、Chrome DevTools MCP 或旧版工具链的场景。

## 一、一行安装官方 Agent Skill

Handoff 仓库内置了标准的 Agent Skill（位于 `skills/handoff/SKILL.md`），兼容 Claude Code、Cursor、Antigravity、Codex 等支持 Skills 规范的客户端。

安装后，AI Agent 会自动掌握以下最佳实践：
- 先查账号与可用 Playbooks，再动手操作网页；
- 优先通过 `handoff mcp-server` 与 `browser_*(account="...")` 驱动隔离窗口；
- 遇到未登录账号时，主动提示你运行 `handoff login` 完成纯净人工登录，绝不尝试在调试模式下硬输密码或绕过验证；
- 严格遵守本地安全边界，不直接窥探 `data/profiles/` 或 `data/vault.db`。

### 安装命令

```bash
# 从 GitHub 一行安装
npx skills add kyoron2/handoff-browser

# 如果你已经克隆了本地仓库，也可以在仓库根目录直接安装
npx skills add .
```

## 二、单账号 CDP 接入（传统 / 脚本场景）

如果你的工作流不走统一 MCP 服务端，而是想把某个账号的独立窗口直接连接到自己的自动化脚本，或者单独接入 `playwright-mcp` / `chrome-devtools-mcp`，可以使用 `handoff cdp` 和 `handoff mcp` 命令。

### 1. 获取单账号本机 CDP 端点

```bash
# 确保账号以本地 CDP 模式启动，并输出 HTTP 端点（例如 http://127.0.0.1:19222）
handoff cdp work

# 输出 WebSocket 调试端点（例如 ws://127.0.0.1:19222/devtools/browser/...）
handoff cdp work --ws
```

所有 CDP 端口均严格绑定在 `127.0.0.1`（默认端口段 `19222–19322`），仅限本机访问。

### 2. 一键生成单账号接入配置片段

`handoff mcp <账号>` 会自动确保该账号已开启本机 CDP，并输出对应客户端的即贴即用片段：

```bash
# 生成 Playwright MCP 单账号配置
handoff mcp work --client playwright-mcp

# 生成 Chrome DevTools MCP 单账号配置
handoff mcp work --client chrome-devtools-mcp

# 生成 Claude Code 单账号添加命令
handoff mcp work --client claude-code

# 生成 Python Playwright 接入代码示例
handoff mcp work --client playwright-py

# 一次性打印上述全部格式的片段
handoff mcp work --client all
```

### 3. Python Playwright 接入示例

通过 `handoff cdp work` 拿到本机地址后，直接在你的 Python 脚本里通过 `connect_over_cdp` 接管已登录会话：

```python
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp("http://127.0.0.1:19222")
    context = browser.contexts[0]
    page = context.new_page()
    page.goto("https://github.com/notifications")
    print(page.title())
    browser.close()
```

::: tip 什么时候选统一 MCP，什么时候选单账号 CDP？
- **日常配合 AI Agent（Claude Code / Cursor / Antigravity / Codex）**：强烈推荐使用[统一 MCP 服务端](/mcp/overview)，配置一次即可随时切换多个账号，还自带 2FA 取码与 Playbooks 剧本。
- **编写自定义 Python / Node.js 爬虫或测试脚本**：使用 `handoff cdp <账号>` 直接连接本机 CDP 端口更轻量直观。
:::
