---
name: handoff
description: Drive isolated, already-logged-in local browser profiles via Handoff (`handoff-browser`) using CLI or MCP/CDP without touching the user's main browser or hitting Chrome 136+ default-profile CDP blocks. Activate when the user asks to automate a logged-in website (Google, GitHub, X, Notion, etc.), switch accounts, get a CDP endpoint, or configure `handoff mcp-server`.
---

# Handoff (`handoff-browser`) Agent Skill

**You log in. Your AI agent drives.**

Handoff manages isolated local Edge/Chrome profiles (`--user-data-dir`) that the user signs into once in a pure browser (zero CDP flags during login, safe for Chrome 136+ and Google DBSC). Your agent then attaches on demand via localhost-only (`127.0.0.1`) CDP or the unified stdio MCP server.

## 1. Check or Bootstrap `handoff`

Check which CLI binary is available first:
- On **Windows installer / portable bundle**, the console binary is `handoff-cli.exe` (and `bin\handoff.cmd` provides the `handoff` alias when added to PATH). **Do NOT invoke GUI `Handoff.exe` for CLI output** — prefer `handoff-cli` / `handoff-cli.exe` on Windows if `handoff` is not found or resolves to `Handoff.exe`.
- If installed via `pip`/`uvx`, `handoff` is directly on PATH.

```bash
# Windows installer / portable bundle (shares data/ with Handoff.exe):
handoff-cli ls          # or .\handoff-cli.exe ls

# Global install or Windows installer with bin\ on PATH:
handoff ls

# Zero-install bootstrap via uvx:
uvx --from handoff-browser handoff ls
```

## 2. Core CLI Workflow

1. **Discover available logged-in accounts**:
   ```bash
   handoff-cli ls       # or: handoff ls
   ```
2. **Launch or reuse an account with localhost CDP enabled**:
   ```bash
   handoff-cli up <label_or_id> --cdp                # starts minimized by default
   handoff-cli up <label_or_id> --cdp --show         # foreground visible (alias: --no-minimize) for human collaboration
   ```
   When `Handoff.exe` is running in the background, `up` automatically delegates to it via localhost IPC so the browser survives after your CLI command exits; otherwise it spawns detached from the parent Job Object.
3. **Verify & get the live CDP endpoint to pass to Playwright / Chrome DevTools MCP**:
   ```bash
   handoff-cli cdp <label_or_id>              # prints http://127.0.0.1:<port>; exits non-zero if stopped or dead
   handoff-cli cdp <label_or_id> --ws         # prints ws://127.0.0.1:<port>/devtools/browser/...
   handoff-cli cdp <label_or_id> --start      # auto-start with CDP if stopped (combine with --show for foreground)
   ```
4. **Generate ready-to-paste client configs**:
   ```bash
   handoff mcp <label_or_id> --client playwright-mcp
   handoff mcp <label_or_id> --client chrome-devtools-mcp
   handoff mcp <label_or_id> --client playwright-py
   ```
5. **Cleanly stop the isolated browser when finished**:
   ```bash
   handoff down <label_or_id>
   ```
6. **Need a new account signed in? Ask the user to run pure HITL login**:
   ```bash
   handoff login <label>
   ```
   Never attempt to enter credentials or bypass 2FA/CAPTCHA inside a CDP-attached browser; let the user sign in via `handoff login` first.
7. **Manage Windows OAuth link-router rules (add/remove URL patterns or switch fallback browser)**:
   ```bash
   handoff router --status --json
   handoff router --add github.com/login auth.openai.com
   handoff router --remove github.com/login
   handoff router --fallback edge    # or chrome
   handoff router --reset-patterns
   ```
   Patterns are case-insensitive URL substrings; non-matching URLs pass straight through to the everyday fallback browser.

## 3. Unified MCP Server (`handoff mcp-server`) — Recommended

Configure `handoff mcp-server` **once** globally — you do **NOT** need to configure a separate Playwright MCP port per account:

```bash
claude mcp add handoff -- handoff mcp-server
```

`handoff mcp-server` includes a **stateless multi-account Playwright MCP router**:
- **11 Core Handoff Tools**:
  - `list_accounts`: list all isolated profiles with non-sensitive metadata (`label`, `email`, `app_url`, `tags`, `notes`, `pinned`, `tier`, `browser`), running status, active CDP ports, and available playbooks (never exposes passwords, TOTP secrets, backup codes, extra keys, or raw proxy credentials).
  - `open_account(account, enable_cdp=True, url=None)`: start/reuse a profile with localhost CDP and return `cdp_http` / `cdp_ws` + `available_playbooks`.
  - `stop_account(account)`: cleanly close the profile's browser and its pooled MCP worker.
  - `list_tabs(account)`: list open tabs (`id`, `title`, `url`) via localhost CDP.
  - `open_url_in_account(account, url)`: open a URL directly inside that account's isolated browser.
  - `get_totp(account)`: return the current 6-digit 2FA code + remaining seconds (never returns raw secret or password).
  - `update_account(account, label=None, email=None, app_url=None, tier=None, browser=None, proxy_url=None, color=None, notes=None, pinned=None, tags=None)`: safely edit non-sensitive account metadata on the user's behalf. Sensitive vault fields (`password`, `totp_secret`, `backup_codes`, `extra_keys`) are strictly inaccessible and cannot be read or overwritten.
  - `request_login(url, account=None, label=None, email=None, browser=None, proxy_url=None, tier=None, tags=None, notes=None)`: start a guided Human-in-the-Loop (HITL) website login handoff. Automatically creates a new isolated account (or reuses an existing one), closes any active CDP session on that profile, and opens a clean, visible, zero-CDP browser window to `url`.
  - `complete_login(account, url=None, attach_cdp=True, label=None, email=None, notes=None, tags=None)`: finalize the login handoff after the user confirms they signed in (e.g. "我登录了"). Gracefully closes the clean window so Chromium flushes cookies/session state to disk, auto-fills detected Google email if available, and re-opens the profile with localhost CDP enabled so automation resumes immediately.
  - `get_playbooks(account, name=None)`: list reusable web playbooks for this account/site (omit `name` for compact metadata, pass `name` for full steps/JS). **Always check `get_playbooks` before exploring a familiar site from scratch.**
  - `save_playbook(account, name, description, content, site=None, scope="account")`: after solving a repeatable web workflow, save verified Markdown steps + stable role/text selectors (never ephemeral refs like `e12`) as a draft playbook for future sessions and other agents.
- **Direct Web Automation (`browser_*(account="...")`)**:
  - Every official `@playwright/mcp` `browser_*` tool (`browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_take_screenshot`, etc.) is exposed with a required `account` parameter (accepts account ID, display label like `"Work"` or `"抖音"`, or email).
  - Simply call `browser_navigate(account="Work", url="https://...")` directly — Handoff lazily starts that account's isolated browser + Playwright MCP worker on demand, strips `account`, and routes the call with zero cross-account state pollution.
  - **First-run warmup**: On a fresh machine, the first `tools/list` pulls `@playwright/mcp` via `npx` (which may take a moment). If only the 11 core tools appear initially, wait for warmup or run `npm i -g @playwright/mcp` once in a terminal, then refresh MCP.

## 4. Guided Website Login Handoff (When a Site Asks to Sign In)

Whenever your task hits a login wall, expired session, QR code, 2FA prompt, or CAPTCHA — or when the user asks you to work on a new website that does not yet have a logged-in Handoff account:

1. **Check existing accounts first** via `list_accounts`.
2. **Never type passwords or attempt to bypass 2FA/CAPTCHA inside a CDP browser.**
3. **Prepare account metadata & open a clean login window** via `request_login`:
   - For a **new website/account**: omit `account` and fill in sensible non-sensitive fields inferred from the task (`url`, `label`, `tags`, `notes`, optional `proxy_url`/`browser`).
   - For an **existing account whose session expired**: pass `account="<id_or_label>"` and `url="<login_or_target_url>"`.
4. **Pause and ask the user to sign in**: tell the user which window and URL you opened, and ask them to reply once finished (e.g., *"请在新打开的独立窗口中完成登录，登录完成后告诉我一声「我登录了」即可"*).
5. **Save session & resume on confirmation**: as soon as the user says they have logged in (e.g., *"我登录了"* / *"I logged in"*), call `complete_login(account="<id_or_label>")`. Handoff gracefully flushes cookies to the isolated profile and re-attaches CDP so you can immediately continue with `browser_*` tools.

## 5. Safe Account Editing

- Use `update_account` whenever the user asks you to rename an account, update its `app_url`, organize `tags`, toggle `pinned`, switch `browser`/`tier`/`proxy_url`, or update `notes`.
- Never ask the user to paste passwords, TOTP secrets, or backup codes into chat or store them in `notes` — sensitive credentials belong exclusively in the Handoff desktop UI vault and are never exposed through MCP.

## 6. Safety Rules

- Always use `127.0.0.1` endpoints returned by `handoff cdp` or `open_account`.
- Never inspect or read files inside `data/profiles/` or `data/vault.db` directly.
- Never launch `handoff ui` on port `18420` from a headless/background shell on Windows (let the user open the desktop app directly).
