# MCP Tools Reference

When you connect an AI client to `handoff mcp-server`, Handoff exposes two layers of tools:

1. **8 Core Handoff Tools** for managing accounts, isolated windows, tabs, 2FA codes, and playbooks.
2. **Stateless Multi-Account `browser_*` Tools** proxied from `@playwright/mcp` with an explicit `account` parameter.

Every `account` argument accepts an **account ID**, **display label** (case-insensitive, e.g. `"work"`), **email address**, or **unique prefix**.

---

## 8 Core Handoff Tools

### 1. `list_accounts`

List all configured isolated browser accounts along with their live running state, localhost CDP port, redacted proxy, and available playbooks.

- **Parameters**: None
- **Returns**: `{ "accounts": [...], "count": <n> }`

### 2. `open_account`

Launch or reuse an isolated browser window for an account. Enables localhost-only CDP debugging by default and returns the CDP endpoints plus available playbooks.

| Parameter | Type | Required | Default | Description |
| :--- | :--- | :---: | :---: | :--- |
| `account` | `string` | Yes | — | Account ID, label, or email |
| `enable_cdp` | `boolean` | No | `true` | Enable localhost-only CDP (`127.0.0.1`) |
| `url` | `string` | No | — | Optional `http://` or `https://` URL to open on launch |

### 3. `stop_account`

Cleanly close the isolated browser window and its pooled Playwright MCP worker for an account.

| Parameter | Type | Required | Description |
| :--- | :--- | :---: | :--- |
| `account` | `string` | Yes | Account ID, label, or email |

### 4. `list_tabs`

List currently open page tabs (`id`, `title`, `url`) in a running account's isolated window via localhost CDP.

| Parameter | Type | Required | Description |
| :--- | :--- | :---: | :--- |
| `account` | `string` | Yes | Account ID, label, or email |

### 5. `open_url_in_account`

Ensure the account's isolated window is running with CDP and open a URL in a new tab (or on launch).

| Parameter | Type | Required | Description |
| :--- | :--- | :---: | :--- |
| `account` | `string` | Yes | Account ID, label, or email |
| `url` | `string` | Yes | Target `http://` or `https://` URL |

### 6. `get_totp`

Return the live 6-digit TOTP 2FA code, remaining validity seconds, and period (`30`) for an account. **Never returns raw TOTP secrets or passwords.**

| Parameter | Type | Required | Description |
| :--- | :--- | :---: | :--- |
| `account` | `string` | Yes | Account ID, label, or email |

### 7. `get_playbooks`

Read reusable web automation playbooks stored for an account or site.

| Parameter | Type | Required | Description |
| :--- | :--- | :---: | :--- |
| `account` | `string` | Yes | Account ID, label, or email |
| `name` | `string` | No | Playbook name, slug, or ID (`<site>/<slug>`). Omit to list compact metadata only. |

### 8. `save_playbook`

Save a reusable web workflow (Markdown steps + optional read-only JS snippet) for future sessions and other agents. Agent-saved playbooks are always stored as `draft` and cannot overwrite user-authored or verified playbooks.

| Parameter | Type | Required | Default | Description |
| :--- | :--- | :---: | :---: | :--- |
| `account` | `string` | Yes | — | Account ID, label, or email |
| `name` | `string` | Yes | — | Short descriptive title |
| `description` | `string` | Yes | — | One-sentence summary of when to use it |
| `content` | `string` | Yes | — | Markdown steps, target URL, and stable role/text selectors |
| `site` | `string` | No | — | Optional domain (e.g. `mail.google.com`, `github.com`) |
| `scope` | `string` | No | `"account"` | `"account"` (this account only) or `"all"` (shared across accounts on the same site) |

---

## Stateless Multi-Account `browser_*` Tools

Handoff embeds a stateless Playwright MCP router that discovers the official `@playwright/mcp` toolset and injects a required `account` parameter into every `browser_*` tool, including:

- `browser_navigate(account="work", url="https://...")`
- `browser_snapshot(account="work")`
- `browser_click(account="work", ...)`
- `browser_type(account="work", ...)`
- `browser_take_screenshot(account="work", ...)`
- `browser_evaluate(account="work", ...)`
- Plus all other standard `@playwright/mcp` tools (`browser_tabs`, `browser_wait_for`, `browser_press_key`, etc.).

### How Routing Works

1. You call `browser_navigate(account="work", url="https://github.com/notifications")`.
2. Handoff resolves `"work"`, lazily starts that account's isolated window with localhost CDP if it is not already running, and spins up a dedicated Playwright MCP worker bound to that window.
3. Handoff strips the `account` field and forwards the call to that account's worker.
4. Calling `browser_navigate(account="personal", ...)` in the very next turn routes to a completely separate browser window and worker—with **zero cross-account state pollution**.

When you finish, call `stop_account(account="work")` to close the window and release its worker memory.
