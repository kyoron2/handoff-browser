---
name: handoff
description: Drive isolated, already-logged-in local browser windows via Handoff's unified MCP server (`handoff-mcp`) without touching the user's main browser. Activate when the user asks to automate a logged-in website (Google, GitHub, X, Notion, etc.), switch accounts, or run guided login handoffs.
---

# Handoff (`handoff-browser`) Agent Skill

**You log in. Your AI agent drives.**

Handoff provides two clean entry points:
1. **Desktop App (`Handoff.exe`)** — for humans to manage isolated browser windows, proxies, AI guardrails/emergency stop, audit logs, playbooks, and 1-click MCP setup.
2. **Unified MCP Server (`handoff-mcp.exe` / `python -m hub.mcp`)** — the **single** entry point for AI agents. Every tool call passes through unified AI guardrails (global emergency stop, per-window pause/read-only/domain allowlist), cross-process leases, and audit logging.

## 1. Unified MCP Tools (11 Core Tools + Proxied `browser_*`)

- **Core Handoff Tools**:
  - `list_accounts`: list all isolated windows with non-sensitive metadata, live running state, CDP port, `global_ai_paused`, and matching playbooks.
  - `open_account(account, enable_cdp=True, url=None)`: launch or reuse an isolated browser window with localhost CDP.
  - `stop_account(account)`: cleanly stop the browser window and its pooled Playwright worker.
  - `list_tabs(account)`: list open tabs (`id`, `title`, `url`) via localhost CDP.
  - `open_url_in_account(account, url)`: open an `http(s)` URL inside the isolated window.
  - `get_totp(account)`: return the ephemeral 6-digit 2FA code and remaining seconds (never exposes raw secrets or passwords).
  - `update_account(account, ...)`: safely edit non-sensitive metadata (`label`, `email`, `app_url`, `browser`, `proxy_url`, `color`, `notes`, `pinned`, `tags`). Credential fields (`password`, `totp_secret`, `backup_codes`, `extra_keys`) are strictly forbidden.
  - `request_login(url, account=None, label=None, email=None, browser=None, proxy_url=None, tags=None, notes=None)`: open a clean, zero-CDP browser window for the user to sign in manually.
  - `complete_login(account, url=None, attach_cdp=True, label=None, email=None, notes=None, tags=None)`: flush the session to disk after the user confirms sign-in, auto-detect email when available, and re-attach CDP.
  - `get_playbooks(account, name=None)`: list or fetch reusable playbooks stored in Handoff's database. **Always check before exploring a familiar site from scratch.**
  - `save_playbook(account, name, description, content, site=None, scope="account")`: save a verified workflow as a draft playbook (cannot overwrite user-verified playbooks).

- **Direct Web Automation (`browser_*(account="...")`)**:
  - Official `@playwright/mcp` tools (`browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_take_screenshot`, etc.) are routed per account automatically.
  - Pass `account="<id_or_label_or_email>"` on every call — Handoff manages lazy startup, guardrails, leases, and audit logs transparently.

## 2. Guided Website Login Handoff (HITL)

Whenever you hit a login wall, expired session, QR code, 2FA prompt, or CAPTCHA:
1. Check `list_accounts` first.
2. Never type passwords or bypass 2FA/CAPTCHA inside a CDP browser.
3. Call `request_login(url=..., account=...)` (omit `account` for a new site).
4. Pause and ask the user to finish signing in inside the newly opened isolated window.
5. After the user confirms ("我登录了"), call `complete_login(account=...)` and continue with `browser_*`.

## 3. Safety Rules

- All MCP operations respect Handoff's global emergency stop and per-window guardrails — never try to bypass blocked tools by connecting to CDP directly.
- Never inspect or read files under `data/profiles/` or `data/vault.db` directly.
- Never ask users to paste passwords, TOTP secrets, or backup codes into chat.
