# Handoff (`handoff-browser`)

**You log in. Your AI agent drives. Isolated, logged-in browser profiles for every account.**

[中文文档 (README_CN.md)](./README_CN.md) · [Security Promise (SECURITY.md)](./SECURITY.md) · [Advanced Proxy Guide (FlClash)](./docs/advanced_flclash.md)

---

## The Problem (Chrome 136+ & DBSC Era)

If you use AI coding or browser agents (Claude Code, Cursor, Antigravity, Playwright MCP, Chrome DevTools MCP), you immediately hit three walls:

1. **Chrome 136+ blocks CDP on your default profile** — launching remote debugging against your main browser now fails with:
   > `DevTools remote debugging requires a non-default data directory`
   And attaching to your daily browser exposes every personal banking, work, and session cookie to the agent.
2. **Logging in inside an automated browser gets blocked** — Google, GitHub, X, and Notion increasingly flag CDP-attached or headless sign-in flows (*"This browser or app may not be secure"*), while Device Bound Session Credentials (DBSC) tie cookies to the local OS/hardware.
3. **Ephemeral `--isolated` sessions forget everything** — every agent run wipes your login state, forcing endless 2FA/Passkey prompts.

---

## How Handoff Works

```text
[1. You Log In (Pure Browser)]     [2. Isolated Local Profile]     [3. Agent Drives (Localhost CDP/MCP)]
handoff login work           --->  data/profiles/<id>/       --->  handoff up work --cdp / handoff mcp-server
Zero CDP flags during login        Zero main-browser overlap       127.0.0.1 only · Works with any MCP client
```

1. **Pure Human-in-the-Loop (HITL) Sign-In**: `handoff login` opens a clean, dedicated Edge/Chrome `--user-data-dir` **without** `--remote-debugging-port`. You sign in once using your real password, Passkey, or phone prompt (Google, GitHub, X, Notion, or any site).
2. **Unified Zero-Dependency MCP Server (`handoff mcp-server`)**: Configure **once** in Claude Code, Cursor, or Antigravity (1-click install from the desktop app, including the Agent Skill) to list accounts, launch/stop isolated windows with localhost CDP, inspect tabs, open URLs, run Playwright actions, and fetch live 6-digit TOTP codes — without ever exposing raw passwords or secrets.
3. **Native Desktop App + CLI**: Use the `handoff` CLI from any terminal or launch the native desktop app (`pywebview` + system tray) for visual account management, 1-click MCP + Skill setup, per-account HTTP/SOCKS5 proxies, and Windows OAuth browser routing (`handoff router`).

---

## Comparison

| Capability | **Handoff** (`handoff-browser`) | `chrome-devtools-mcp --autoConnect` | `playwright-mcp --isolated` | Browserbase (Cloud) |
| :--- | :---: | :---: | :---: | :---: |
| **100% Local & Open Source (MIT)** | Yes | Yes | Yes | Cloud SaaS |
| **Zero Main-Browser Cookie Exposure** | Yes (dedicated `--user-data-dir`) | No (attaches to main browser) | Yes | Yes |
| **Chrome 136+ & DBSC Safe Login** | Yes (zero CDP during sign-in) | Manual workaround | No (launches under automation) | Remote live-view |
| **Persistent Multi-Account Profiles** | Yes (Hot / Cold tiers) | Single active browser | No (ephemeral) | Paid contexts |
| **Unified Multi-Account MCP Server** | Yes (`handoff mcp-server`) | Single target | Single target | SDK / API |
| **Local Vault + Live TOTP + OAuth Router** | Yes | No | No | No |

---

## Quickstart

### Install the CLI (`handoff`)

Requires **Python 3.10+** (Windows, macOS, or Linux) with **Microsoft Edge** or **Google Chrome** installed.

```bash
# Recommended: install directly from GitHub via uv
uv tool install git+https://github.com/kyoron2/handoff-browser.git

# Or from a local clone (dev install)
git clone https://github.com/kyoron2/handoff-browser.git
cd handoff-browser
python -m venv .venv
.\.venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -e . --no-build-isolation --no-deps
```

> **Windows Standalone Installer**: Download `Handoff-Setup-x64.exe` or portable `Handoff-windows-x64.zip` from [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases) — no Python setup required.

### Install the Agent Skill (1-Line)

Teach Claude Code, Cursor, Antigravity, or Codex how to drive Handoff automatically:

```bash
# Install directly from a local clone
npx skills add .

# Or from GitHub (once public)
npx skills add kyoron2/handoff-browser
```

(The skill lives at [`skills/handoff/SKILL.md`](./skills/handoff/SKILL.md).)

### Daily CLI Workflow

```bash
# 1. Pure official login (zero CDP during sign-in; auto-detects account)
handoff login work

# 2. List all isolated profiles, running state, and active CDP ports
handoff ls

# 3. Launch an account normally, in App mode, or with localhost CDP enabled
handoff up work
handoff up work --app
handoff up work --cdp

# 4. Print active CDP endpoint (http://127.0.0.1:<port> or ws://...)
handoff cdp work
handoff cdp work --ws

# 5. Start the Unified stdio MCP Server (configure ONCE to control ALL accounts)
handoff mcp-server

# 6. Or generate per-account MCP / Playwright snippets
handoff mcp work --client claude-code
handoff mcp work --client playwright-mcp
handoff mcp work --client chrome-devtools-mcp
handoff mcp work --client playwright-py

# 7. Cleanly stop an isolated browser window
handoff down work

# 8. Optional: Windows OAuth Default Browser Router (1-click account picker for 127.0.0.1 callbacks)
handoff router --status
handoff router --register

# 9. Open the Native Desktop App
handoff ui
```

> **Windows Standalone `.exe`**: Run `python build_exe.py` locally or download `Handoff-windows-x64.zip` from GitHub Releases.

---

## Security & Advanced Docs

- Read our **[Security Promise (`SECURITY.md`)](./SECURITY.md)** — Handoff never decrypts browser cookies or passwords, never touches your main browser profile, and binds all debugging ports strictly to `127.0.0.1`.
- Need per-account fixed exit IPs across devices? See the optional **[Advanced FlClash Proxy Guide (`docs/advanced_flclash.md`)](./docs/advanced_flclash.md)**.

---

## License & Community

Released under the [MIT License](./LICENSE).

Community & Friends: [LINUX DO](https://linux.do/) · [Contributing Guide](./CONTRIBUTING.md)
