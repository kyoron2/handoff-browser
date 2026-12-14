# Agent Skill & Single-Account CDP

In addition to the unified MCP server, Handoff provides a 1-line **Agent Skill** and direct **single-account CDP / Playwright snippets** for custom scripts or standalone tools.

---

## Install the Agent Skill (1-Line)

Install the official Handoff Skill (`skills/handoff/SKILL.md`) so Claude Code, Cursor, Antigravity, or Codex automatically knows how to discover accounts, open isolated windows, check Playbooks before exploring a site, and follow safety rules:

```bash
# Install from GitHub
npx skills add kyoron2/handoff-browser

# Or install directly from a local git clone
npx skills add .
```

The Skill teaches your agent to:
- Prefer the unified `handoff mcp-server` and stateless `browser_*(account="...")` routing.
- Check `get_playbooks` before spending turns exploring a familiar website from scratch.
- Ask you to sign in via `handoff login <label>` instead of trying to enter passwords or bypass 2FA inside an automated window.
- Never touch `data/profiles/` or `data/vault.db` directly.

---

## Single-Account CDP Endpoints

If you are writing your own Playwright, Puppeteer, or CDP script and just want the live localhost debugging endpoint for a single account:

```bash
# Ensure the account is running with CDP and print http://127.0.0.1:<port>
handoff cdp work

# Print the full WebSocket debugger URL (ws://127.0.0.1:<port>/devtools/browser/...)
handoff cdp work --ws
```

---

## Generate Ready-to-Paste Single-Account Snippets

Need a standalone config pointing to one specific account's CDP port? Use `handoff mcp <account>`:

```bash
# Playwright MCP config for a single account
handoff mcp work --client playwright-mcp

# Chrome DevTools MCP config
handoff mcp work --client chrome-devtools-mcp

# Claude Code CLI snippet
handoff mcp work --client claude-code

# Python Playwright connect_over_cdp() snippet
handoff mcp work --client playwright-py

# Print all formats at once
handoff mcp work --client all
```

::: tip Prefer the Unified MCP Server for Daily Use
If you work with more than one account, configure `handoff mcp-server` once instead of generating per-account configs. See [Unified MCP Server Overview](/en/mcp/overview).
:::
