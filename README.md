# Handoff (`handoff-browser`)

**You log in. Your AI agent drives. Isolated, persistent local browser windows for every account.**

[中文文档 (README_CN.md)](./README_CN.md) · [Download Windows Installer (Releases)](https://github.com/kyoron2/handoff-browser/releases) · [Security Promise (SECURITY.md)](./SECURITY.md)

---

## Why Handoff?

If you use AI coding or browser agents (Claude Code, Cursor, Antigravity, Codex, Playwright MCP), you quickly run into three everyday frustrations:

1. **Playwright keeps launching fresh browsers and forgets your login state** — every run starts from scratch, forcing endless passwords, QR scans, and 2FA prompts with no reusable workflow.
2. **Chrome remote debugging keeps nagging you to click "Allow" (and exposes your daily browser)** — Chrome 136+ blocks remote debugging on your default profile, and attaching an agent to your main browser puts your banking, email, and password manager cookies at risk.
3. **No clean way to isolate multiple accounts and let AI call any of them on demand** — switching between work, open-source, social, and test accounts is messy, and agents lack a single unified MCP entry point to pick an account by name.

**Handoff fixes this with one simple split: you sign in once inside a clean, isolated browser window; your session persists locally; and any AI agent can drive any account by name whenever you ask.**

---

## How It Works

```text
[1. You Log In (Clean Window)]     [2. Isolated Local Profile]     [3. Agent Drives (127.0.0.1 MCP/CDP)]
handoff login work           --->  data/profiles/<id>/       --->  1-Click MCP + Skill / handoff mcp-server
Zero CDP flags during login        Zero main-browser overlap       Localhost only · Works with 10+ AI clients
```

---

## Key Features

- **Isolated, Persistent Multi-Account Windows**: Every account gets its own local Edge/Chrome `--user-data-dir`. Sign-in runs with zero CDP/automation flags (native Passkeys, QR codes, and 2FA work cleanly), and sessions persist without ever touching your main browser.
- **AI Cockpit, Guardrails & Global Emergency Stop (v2.x)**: Real-time MCP operation audit feed with multi-field filtering and formula-safe CSV/JSON export, per-window **Read-Only** / **Domain Allowlist** / **Pause AI** guardrails (plus 1-click **Pause All / Resume All AI** emergency stop), and cross-process **AI Leases** to prevent multi-agent collisions.
- **1-Click Unified MCP Server + Agent Skill (10+ AI Clients)**: Configure **once** from the desktop app for Claude Code, Cursor, Antigravity, Codex, OpenCode, Gemini CLI, VS Code, Trae, or Cline/Roo — control every account through a single stateless MCP router.
- **Zero-Cookie Login Health Radar**: Inspect localhost CDP tab URLs/titles (with query strings stripped) across one or all running isolated windows to detect expired sessions without ever reading cookies or browser credential databases.
- **Workspace Sets, Quick Launch & Daily Ergonomics**: Group isolated windows into named **Workspace Sets** for 1-click launch/stop, restore yesterday's active windows, pin & color-code windows (8 low-saturation badges), jump with `Ctrl/Cmd+K` or `Alt+1..9`, and safely clear idle browser caches without losing login state.
- **Per-Account Proxy & Global Proxy Profiles (HTTP / SOCKS5)**: Save reusable named proxy presets (credentials strictly redacted in all APIs), bind per window, or force direct (`--no-proxy-server`) — with 1-click TCP latency & exit-IP testing (FlClash/Mihomo rules remain available as an optional advanced preset).
- **Web Playbooks & Sanitized Inventory Templates**: Save verified site workflows per account, and export/import 100% sanitized Markdown/JSON window inventories (zero passwords, TOTP secrets, proxy credentials, or cookies).
- **Windows OAuth Link Router & Local Encrypted Vault (`get_totp`)**: Route local CLI/IDE OAuth callbacks straight into the chosen isolated window, and optionally store TOTP secrets locally (Windows DPAPI) so agents only receive ephemeral 6-digit codes.

---

## Interface Preview (v2)

Clean, calm local desktop UI (light & dark themes) built for managing isolated browser windows and supervising AI agents:

| Slim Isolated Windows & Workspace Sets (Light) | Aligned Cards & 8-Color Badges (Dark) |
| :---: | :---: |
| ![Isolated Windows Light](docs/screenshots/hf_v213_01_clean_cards_alt1.png) | ![Isolated Windows Dark](docs/screenshots/hf_v29_02_dark_aligned.png) |

| AI Cockpit, Time-Range Audit & Global Pause (Dark) | Tag Manager & Batch Governance (Dark) |
| :---: | :---: |
| ![AI Cockpit Dark v2.18](docs/screenshots/hf_v218_02_cockpit_dark_v218.png) | ![Tag Manager Dark](docs/screenshots/hf_v213_02_manage_tags_dark.png) |

---

## Comparison

| Capability | **Handoff** (`handoff-browser`) | Ephemeral `playwright-mcp` | Attaching Main Chrome | Cloud Browser SaaS |
| :--- | :---: | :---: | :---: | :---: |
| **100% Local & Open Source (MIT)** | Yes | Yes | Yes | Paid SaaS |
| **Persistent Login State (No Repeated 2FA)** | Yes | Wiped on exit | Manual workarounds | Paid contexts |
| **Zero "Allow Debugging" Nag & Main-Browser Isolation** | Yes (dedicated profiles) | Yes | Prompts + exposes main cookies | Yes |
| **Multi-Account Switching & Unified MCP Router** | Yes (`handoff mcp-server`) | Single target | Single browser | Custom SDK |
| **Per-Account HTTP/SOCKS5 Proxy + Live Probe** | Built-in | No | No | Paid proxy |
| **Windows OAuth Router + Playbooks + Live 2FA** | Built-in | No | No | No |

---

## Quickstart

### Option 1: Windows Standalone Installer (Recommended)

No Python setup required — download from [GitHub Releases](https://github.com/kyoron2/handoff-browser/releases):
- **`Handoff-Setup-x64.exe`**: Standard Windows installer.
- **`Handoff-windows-x64.zip`**: Portable zip bundle (`Handoff.exe`).

### Option 2: Install the CLI (Windows / macOS / Linux)

Requires **Python 3.10+** with **Microsoft Edge** or **Google Chrome** installed.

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

### Install the Agent Skill (1-Line)

Teach Claude Code, Cursor, Antigravity, or Codex how to drive Handoff automatically (also installed automatically by the desktop app's 1-click MCP button):

```bash
npx skills add kyoron2/handoff-browser
```

### Daily CLI Workflow

```bash
# 1. Pure official login (zero CDP during sign-in; persists isolated session)
handoff login work

# 2. List all isolated windows, running state, and active CDP ports
handoff ls

# 3. Launch an account normally, in App mode, or with localhost CDP enabled
handoff up work
handoff up work --app
handoff up work --cdp

# 4. Start the Unified stdio MCP Server (configure ONCE to control ALL accounts)
handoff mcp-server

# 5. Cleanly stop an isolated browser window
handoff down work

# 6. Optional: Windows OAuth Default Browser Router
handoff router --status
handoff router --register

# 7. Run read-only environment diagnostics (Python, browsers, MCP, data dir, port)
handoff doctor
handoff doctor --json

# 8. Open the Native Desktop App
handoff ui
```

### Python SDK (3-Line Agent Integration)

Connect any Python automation framework directly to an already-logged-in isolated browser window over localhost CDP (zero external dependencies):

```python
from hub import HandoffClient

# 1. Playwright (Python)
with HandoffClient().connect("work") as sess:
    browser = playwright.chromium.connect_over_cdp(sess.cdp_http)
    page = browser.contexts[0].pages[0]

# 2. Browser-Use / Stagehand (pass sess.cdp_http or sess.cdp_ws)
sess = HandoffClient().connect("work")
# Browser-Use: Browser(config=BrowserConfig(cdp_url=sess.cdp_http))
# Stagehand:   Stagehand(env="LOCAL", local_browser_launch_options={"cdp_url": sess.cdp_ws})
```

---

## Security & Advanced Docs

- Read our **[Security Promise (`SECURITY.md`)](./SECURITY.md)** — Handoff never decrypts browser cookies or passwords, never touches your main browser profile, and binds all debugging ports strictly to `127.0.0.1`.
- Optional proxy routing preset: **[Advanced FlClash Proxy Guide (`docs/advanced_flclash.md`)](./docs/advanced_flclash.md)**.

---

## License & Community

Released under the [MIT License](./LICENSE).

Community & Friends: [LINUX DO](https://linux.do/) · [Contributing Guide](./CONTRIBUTING.md)
