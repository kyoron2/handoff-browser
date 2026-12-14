# Troubleshooting

Quick fixes for the most common setup and runtime issues.

---

## Chrome 136+ refuses remote debugging (`non-default data directory`)

**Symptom**: Running Chrome/Edge with `--remote-debugging-port` fails with:
> `DevTools remote debugging requires a non-default data directory`

**Why it happens**: Starting with Chrome 136+, Chromium blocks remote debugging against the default browser profile directory for security reasons.

**Fix**: Always launch accounts through Handoff (`handoff up <account> --cdp` or via MCP). Handoff automatically assigns every account its own non-default `--user-data-dir` under `data/profiles/<account_id>/`.

---

## "This browser or app may not be secure" during sign-in

**Symptom**: Google, GitHub, X, or another site rejects your login when you try to sign in while an AI agent is attached.

**Why it happens**: Modern login flows detect active CDP / automation flags and block sign-in attempts inside automated windows.

**Fix**:
1. Close the automated window (`handoff down <account>`).
2. Sign in using pure human login: `handoff login <label>` (or **Add Account → Official Sign-In** in the desktop app), which launches with **zero CDP flags**.
3. Once signed in, let your AI agent attach via `handoff mcp-server` or `handoff up <label> --cdp`.

---

## Local profile clone warns that Cookies could not be copied

**Symptom**: `handoff import` prints `Cookies copied: NO` or a lock warning.

**Why it happens**: On Windows, Microsoft Edge and Google Chrome hold an exclusive lock on the `Cookies` database while running.

**Fix**: Completely quit your main Edge or Chrome browser (check the system tray to ensure background processes are closed), run `handoff import` again, and then reopen your main browser. Your original profile is never modified.

---

## AI client cannot find `handoff` when starting MCP

**Symptom**: Claude Code, Cursor, Antigravity, or Codex reports `command not found: handoff` or fails to start the MCP server.

**Fix**:
- **Windows standalone `.exe` users**: Use the full absolute path to `Handoff.exe` in your MCP config (for example, `"C:\\Apps\\Handoff\\Handoff.exe"` with `args: ["mcp-server"]`).
- **Source / `.venv` users**: Use the full path to your virtualenv executable (for example, `"C:\\path\\to\\handoff-browser\\.venv\\Scripts\\handoff.exe"` on Windows or `/path/to/handoff-browser/.venv/bin/handoff` on macOS/Linux).
- You can copy the exact pre-filled path from the Handoff desktop app under **Agent / MCP**.

---

## Core MCP tools work, but `browser_*` tools are missing

**Symptom**: `list_accounts` and `open_account` appear in your AI client, but `browser_navigate` / `browser_snapshot` / `browser_click` do not.

**Why it happens**: The 8 core Handoff tools run in pure Python, while the routed `browser_*` tools use Node.js (`npx`) to launch `@playwright/mcp` workers on demand.

**Fix**:
1. Install Node.js 18+ and verify `npx --version` works in your terminal.
2. Restart your AI client so it refreshes the MCP `tools/list` response.

---

## Local Ports Reference

Handoff binds all local services strictly to `127.0.0.1` (never `0.0.0.0`):

| Port(s) | Purpose |
| :--- | :--- |
| `127.0.0.1:18420` | Default Handoff desktop UI & local HTTP API |
| `127.0.0.1:19222–19322` | On-demand per-account CDP debugging ports |
| `127.0.0.1:17891+` | Optional FlClash / Mihomo multi-port proxy listeners |

If port `18420` is already in use by another application, launch the UI on an alternate port:

```bash
handoff ui --port 18430
```
