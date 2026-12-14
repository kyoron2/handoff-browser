# Quickstart

**You log in. Your AI agent drives.**

Handoff Browser (`handoff-browser`) gives every account its own isolated Edge or Chrome window, so you can sign in once like a normal user and let your AI coding or browser agent take over on demand—without touching your daily browser.

## Prerequisites

- **Browser**: Microsoft Edge or Google Chrome installed locally.
- **OS**: Windows (recommended, full desktop + OAuth router support), macOS, or Linux.
- **Python**: Python 3.10+ if installing from source or via CLI tools.

---

## 1. Install Handoff

Choose the installation method that fits your workflow:

### Option A: Windows Standalone Desktop App (Recommended)

Download the pre-built `Handoff-windows-x64.zip` package from [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases), unzip it to a folder of your choice, and run `Handoff.exe`.

- No Python installation required.
- Includes the native desktop UI, system tray, and the unified MCP server (`Handoff.exe mcp-server`).

### Option B: Install from Source (`pip install -e .`)

Best if you want the `handoff` CLI on Windows, macOS, or Linux, or want to run the latest code from GitHub:

```bash
git clone https://github.com/kyoron2/handoff-browser.git
cd handoff-browser
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate

pip install -e . --no-build-isolation --no-deps
```

Verify the installation:

```bash
handoff ls
```

::: tip Optional: PyPI / `uv` install
Once published to PyPI, you can also install the CLI globally with `uv tool install handoff-browser` or run it zero-install via `uvx --from handoff-browser handoff ls`.
:::

---

## 2. Three Steps to Your First AI-Driven Session

### Step 1: Sign in Once (Pure Browser, Zero Automation Flags)

Run `handoff login` (or click **Add Account → Official Sign-In** in the desktop app):

```bash
handoff login work
```

Handoff opens a clean, separate Edge/Chrome window **without** any remote debugging flags. Sign in normally with your password, Passkey, or phone prompt—whether for Google, GitHub, X, Notion, or any web app. Once Handoff detects your account (or you press `Enter`), the isolated profile is saved.

> Want to bring over an existing Edge/Chrome profile instead? See [Accounts & Local Cloning](/en/guide/accounts-and-clone).

### Step 2: Connect Your AI Agent (Configure Once)

Add Handoff's unified MCP server once to your AI client. For example, in Claude Code:

```bash
claude mcp add handoff -- handoff mcp-server
```

Using Cursor, Antigravity, Codex, or the Windows `.exe`? See [MCP Overview & Client Setup](/en/mcp/overview) for ready-to-paste snippets.

### Step 3: Let Your Agent Drive

Ask your AI agent to work inside that account directly:

> *"Open my `work` account, check my unread emails, and summarize anything urgent."*

Under the hood, Handoff launches the `work` isolated window with localhost-only debugging enabled, routes browser actions strictly to that account, and leaves your daily browser completely untouched.

---

## Daily CLI Cheat Sheet

```bash
handoff ls                  # List all accounts, running status, and CDP ports
handoff up work             # Open the 'work' isolated window normally
handoff up work --app       # Open in distraction-free App mode
handoff up work --cdp       # Open with localhost CDP debugging enabled
handoff down work           # Cleanly close the 'work' window
handoff ui                  # Launch the local desktop UI
```

## Next Steps

- Understand how Handoff keeps your main browser safe: [What Is an Isolated Window?](/en/guide/isolated-window)
- Configure Claude Code, Cursor, Antigravity, or Codex: [Unified MCP Overview](/en/mcp/overview)
- Set up per-account proxies: [Proxy Configuration](/en/guide/proxy)
