# Handoff (`handoff-browser`)

**You log in. Your AI agent drives. Isolated, persistent local browser windows for every account.**

[中文文档 (README_CN.md)](./README_CN.md) · [Download Windows Installer (Releases)](https://github.com/kyoron2/handoff-browser/releases) · [Security Promise (SECURITY.md)](./SECURITY.md)

---

## Why Handoff?

1. **Playwright keeps launching fresh browsers and forgets your login state.**
2. **Chrome 136+ blocks remote debugging on your default profile** and exposes daily cookies.
3. **Multi-account switching for AI agents lacks a unified, governed MCP entry point.**

**Handoff solves all three with a clean split: a Desktop App (`Handoff.exe`) for humans, and a single Unified MCP Server (`handoff-mcp.exe`) for AI agents.**

---

## Key Features

- **Isolated, Persistent Multi-Account Windows**: Every account gets its own local Edge/Chrome `--user-data-dir`. Sign-in runs with zero CDP/automation flags (Passkeys, QR codes, and 2FA work natively).
- **AI Cockpit, Guardrails & Global Emergency Stop**: Every MCP call (both core Handoff tools and proxied `browser_*` tools) passes through unified guardrails (global pause switch, per-window pause/read-only/domain allowlist), PID-checked cross-process leases, and audit logging with formula-safe CSV/JSON export.
- **1-Click Unified MCP + Agent Skill Setup**: Inject `handoff-mcp` into Claude Code, Cursor, Antigravity, Codex, OpenCode, Gemini CLI, VS Code, Trae, or Cline directly from the desktop app.
- **Zero-Cookie Login Health Radar**: Inspect localhost CDP tab URLs (query strings stripped) to catch expired logins without ever touching cookies.
- **Database-Unified Playbooks & Encrypted Backups**: Reusable site playbooks live in SQLite (`vault.db`) alongside accounts, proxy presets, workspace sets, and settings — legacy `data/playbooks/*.md` files auto-migrate on startup. Portable `.ghub` backups preserve account IDs, guardrails, proxies, and playbooks.
- **Per-Account HTTP/SOCKS5 Proxy & Windows OAuth Router**: Configure named proxy presets with TCP/exit-IP probes, and route local OAuth callbacks straight into the chosen isolated window.

---

## Quickstart

### 1. Download the Desktop App (Recommended)

Download from [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases):
- **`Handoff-Setup-x64.exe`**: Standard per-user Windows installer (bundles `Handoff.exe` + `handoff-mcp.exe`).
- **`Handoff-windows-x64.zip`**: Portable zip archive.

### 2. Connect Your AI Agent (1-Click in App)

Open **Handoff** → **Agent Integration**, and click **Install** for Claude Code, Cursor, Antigravity, Codex, OpenCode, Gemini CLI, VS Code, Trae, or Cline. Handoff configures the unified `handoff-mcp` server and installs the Skill locally.

Or install the Agent Skill manually:

```bash
npx skills add kyoron2/handoff-browser
```

### 3. Run from Source (Development)

```bash
git clone https://github.com/kyoron2/handoff-browser.git
cd handoff-browser
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -e .
.venv\Scripts\python.exe app.py
```

For MCP stdio from source:

```bash
.venv\Scripts\python.exe -m hub.mcp
```

---

## Security & License

Read **[SECURITY.md](./SECURITY.md)**. Handoff never decrypts or uploads browser cookies, never touches your main browser profile, and binds all debugging ports strictly to `127.0.0.1`.

Released under the [MIT License](./LICENSE).
