---
name: handoff
description: Drive isolated, already-logged-in local browser profiles via Handoff (`handoff-browser`) using CLI or MCP/CDP without touching the user's main browser or hitting Chrome 136+ default-profile CDP blocks. Activate when the user asks to automate a logged-in website (Google, GitHub, X, Notion, etc.), switch accounts, get a CDP endpoint, or configure `handoff mcp-server`.
---

# Handoff (`handoff-browser`) Agent Skill

**You log in. Your AI agent drives.**

Handoff manages isolated local Edge/Chrome profiles (`--user-data-dir`) that the user signs into once in a pure browser (zero CDP flags during login, safe for Chrome 136+ and Google DBSC). Your agent then attaches on demand via localhost-only (`127.0.0.1`) CDP or the unified stdio MCP server.

## 1. Check or Bootstrap `handoff`

Check whether `handoff` is installed; if not, run it zero-install via `uvx`:

```bash
# If installed globally or in venv:
handoff ls

# Zero-install bootstrap via uvx:
uvx --from handoff-browser handoff ls
```

## 2. Core CLI Workflow

1. **Discover available logged-in accounts**:
   ```bash
   handoff ls
   ```
2. **Launch or reuse an account with localhost CDP enabled**:
   ```bash
   handoff up <label_or_id> --cdp
   ```
3. **Get the live CDP endpoint to pass to Playwright / Chrome DevTools MCP**:
   ```bash
   handoff cdp <label_or_id>        # prints http://127.0.0.1:<port>
   handoff cdp <label_or_id> --ws   # prints ws://127.0.0.1:<port>/devtools/browser/...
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
- **8 Core Handoff Tools**:
  - `list_accounts`: list all isolated profiles, running status, active CDP ports, and available playbooks.
  - `open_account(account, enable_cdp=True, url=None)`: start/reuse a profile with localhost CDP and return `cdp_http` / `cdp_ws` + `available_playbooks`.
  - `stop_account(account)`: cleanly close the profile's browser and its pooled MCP worker.
  - `list_tabs(account)`: list open tabs (`id`, `title`, `url`) via localhost CDP.
  - `open_url_in_account(account, url)`: open a URL directly inside that account's isolated browser.
  - `get_totp(account)`: return the current 6-digit 2FA code + remaining seconds (never returns raw secret or password).
  - `get_playbooks(account, name=None)`: list reusable web playbooks for this account/site (omit `name` for compact metadata, pass `name` for full steps/JS). **Always check `get_playbooks` before exploring a familiar site from scratch.**
  - `save_playbook(account, name, description, content, site=None, scope="account")`: after solving a repeatable web workflow, save verified Markdown steps + stable role/text selectors (never ephemeral refs like `e12`) as a draft playbook for future sessions and other agents.
- **Direct Web Automation (`browser_*(account="...")`)**:
  - Every official `@playwright/mcp` `browser_*` tool (`browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_take_screenshot`, etc.) is exposed with a required `account` parameter (accepts account ID, display label like `"Work"` or `"抖音"`, or email).
  - Simply call `browser_navigate(account="Work", url="https://...")` directly — Handoff lazily starts that account's isolated browser + Playwright MCP worker on demand, strips `account`, and routes the call with zero cross-account state pollution.

## 4. Safety Rules

- Always use `127.0.0.1` endpoints returned by `handoff cdp` or `open_account`.
- Never inspect or read files inside `data/profiles/` or `data/vault.db` directly.
- Never launch `handoff ui` on port `18420` from a headless/background shell on Windows (let the user open the desktop app directly).
