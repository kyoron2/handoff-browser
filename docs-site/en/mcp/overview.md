# Unified MCP Server Overview

Handoff ships a built-in, zero-dependency **Model Context Protocol (MCP)** stdio server (`handoff mcp-server`).

Configure it **once** in your AI coding or browser agent to manage and drive **all** of your isolated browser accounts—without setting up a separate Playwright port or config block for each account.

## What You Get Out of the Box

- **8 Core Handoff Tools**: List accounts, open/stop isolated windows, inspect open tabs, open URLs, fetch live 6-digit 2FA codes, and read/save reusable Playbooks.
- **Stateless Multi-Account Playwright Routing**: Every official `@playwright/mcp` `browser_*` tool (`browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_take_screenshot`, etc.) is exposed with an `account` parameter. Just pass `account="work"` and Handoff lazily starts that account's isolated window and routes the action cleanly.
- **Security Built In**: Proxy credentials are automatically masked (`***@`), raw passwords and TOTP secrets are never returned, and all debugging ports stay strictly on `127.0.0.1`.

---

## Client Setup (Configure Once)

Pick your AI client below and paste the configuration:

::: code-group

```bash [Claude Code]
# If 'handoff' CLI is installed in PATH:
claude mcp add handoff -- handoff mcp-server

# Or using the Windows standalone Handoff.exe:
claude mcp add handoff -- "C:\path\to\Handoff.exe" mcp-server
```

```json [Cursor]
// ~/.cursor/mcp.json (or .cursor/mcp.json in your project)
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
// Antigravity MCP configuration (mcp_config.json)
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
# ~/.codex/config.toml
[mcp_servers.handoff]
command = "handoff"
args = ["mcp-server"]

# Or via Codex CLI:
# codex mcp add handoff -- handoff mcp-server
```

:::

::: tip Using the Windows Standalone `.exe` or a Python `.venv`?
If `handoff` is not on your global `PATH`, replace `"handoff"` with the full path to `Handoff.exe` (e.g. `"C:\\Apps\\Handoff\\Handoff.exe"`) or your virtualenv binary (e.g. `"C:\\path\\to\\handoff-browser\\.venv\\Scripts\\handoff.exe"`). You can also copy the exact pre-filled config from the Handoff desktop app under **Agent / MCP**.
:::

---

## Requirement for `browser_*` Tools

The 8 core Handoff tools run in pure Python with zero extra dependencies.

To also expose the routed `browser_*(account="...")` web automation tools, make sure **Node.js (`npx`)** is available on your machine so Handoff can spawn `@playwright/mcp` workers on demand.

## Next Steps

- See every tool and parameter in detail: [MCP Tools Reference](/en/mcp/tools)
- Teach your agent repeatable site workflows: [Playbooks](/en/mcp/playbooks)
- Install the official Agent Skill or generate single-account CDP snippets: [Agent Skill & Single-Account CDP](/en/mcp/skill-and-cdp)
