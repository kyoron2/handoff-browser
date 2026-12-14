# 统一 MCP 服务端

Handoff Browser 内置了零依赖的统一 stdio MCP 服务端（`handoff mcp-server`），同时集成了**无状态多账号 Playwright 路由代理**。

最大的好处是：**只需在你的 AI 客户端里配置一次**，就能同时调度你所有已登录的账号独立窗口——不需要为每个账号单独开端口、写一堆重复的 MCP 配置。

## 为什么推荐统一 MCP 服务端？

- **配置一次，全账号可用**：新增或删除账号时，AI 客户端里的 MCP 配置完全不用改。
- **开箱即用网页自动化**：除了 8 个 Handoff 核心工具外，自动透传官方 `@playwright/mcp` 的全部 `browser_*` 工具，并自动附带 `account` 参数。
- **零跨账号串号**：Agent 直接调用 `browser_navigate(account="work", url="...")` 时，Handoff 会按需拉起 `work` 的独立窗口和专属 Playwright 代理进程，不同账号之间的 Cookie、标签页和状态彻底隔离。
- **敏感凭据不入上下文**：代理密码自动脱敏，2FA 工具只返回 6 位临时动态码，绝不暴露明文密码或原始密钥。

## 各主流 AI 客户端配置

下面给出了 Claude Code、Cursor、Antigravity 与 Codex 的即贴即用配置。

::: tip Windows 独立安装包（`Handoff.exe`）用户注意
如果你使用的是 Windows 独立 `.exe` 而非 Python CLI，只需把下面配置中的 `handoff` 替换为你本机 `Handoff.exe` 的完整路径（例如 `D:\\Tools\\Handoff\\Handoff.exe`）。在 Handoff 桌面端的「**Agent 接入**」面板中，点击一键复制即可自动填好准确路径。
:::

::: code-group

```bash [Claude Code]
# 在终端中运行一行命令即可完成全局注册
claude mcp add handoff -- handoff mcp-server
```

```json [Cursor]
// 写入 ~/.cursor/mcp.json（或项目根目录 .cursor/mcp.json）
{
  "mcpServers": {
    "handoff": {
      "command": "handoff",
      "args": ["mcp-server"]
    }
  }
}
```

```json [Antigravity]
// 在 Antigravity MCP 配置中添加以下服务项
{
  "mcpServers": {
    "handoff": {
      "command": "handoff",
      "args": ["mcp-server"]
    }
  }
}
```

```toml [Codex]
# 写入 ~/.codex/config.toml
[mcp_servers.handoff]
command = "handoff"
args = ["mcp-server"]

# 或者直接通过 Codex CLI 一行添加：
# codex mcp add handoff -- handoff mcp-server
```

:::

## 快速验证是否接入成功

配置保存并重启（或刷新）AI 客户端的 MCP 连接后，可以直接在对话中向 Agent 发送：

> “先调用 Handoff 列出我当前有哪些已配置账号。”

如果配置正确，Agent 会调用 `list_accounts`，返回你的账号清单、运行状态、已开启的本机 CDP 端口以及可用的 Playbooks 剧本列表。

接下来你就可以直接下达真实任务，例如：

> “用 `work` 账号打开 GitHub 通知页，帮我总结今天未读的 PR 评论，完成后关闭窗口。”

Agent 会自动完成：拉起 `work` 独立窗口 → 复用已登录状态访问网页 → 读取页面内容总结 → 完成后调用 `stop_account` 释放资源。

## 前置依赖说明

- **8 个核心管理工具**（账号列表、启停窗口、标签页查看、2FA 取码、Playbooks 读写）：**零额外依赖**，配置完 `handoff mcp-server` 即可直接使用。
- **直接网页操控（`browser_*(account="...")`）**：需要本机已安装 Node.js（`npx` 可用），首次调用时会自动拉起官方 `@playwright/mcp` 进程。

## 下一步

- 查看全部 MCP 工具的参数与返回值：[MCP 工具参考](/mcp/tools)
- 把重复的网页操作沉淀下来给 Agent 复用：[Playbooks 操作剧本](/mcp/playbooks)
- 配合 Agent Skill 或单账号 CDP 连接：[Agent Skill 与单账号 CDP](/mcp/skill-and-cdp)
