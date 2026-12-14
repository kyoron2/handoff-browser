# What Is an Isolated Window?

In Handoff Browser, every account runs inside its own **isolated window**—a dedicated Edge or Chrome profile directory (`data/profiles/<account_id>/`) completely separate from your everyday browser.

## Why Not Attach AI Agents to Your Daily Browser?

If you have tried connecting Claude Code, Cursor, Playwright MCP, or Chrome DevTools MCP directly to your main browser, you have probably hit three major roadblocks:

1. **Chrome 136+ blocks remote debugging on your default profile**  
   Starting with Chrome 136 (and matching Edge releases), Chromium refuses to start DevTools remote debugging against the default user data directory:
   > `DevTools remote debugging requires a non-default data directory`

2. **Your daily browser holds everything**  
   Attaching an AI agent to your primary browser exposes personal banking tabs, work SSO sessions, and password-manager extensions that the agent has no business seeing.

3. **Logging in under automation triggers security blocks**  
   Signing into Google, GitHub, X, or Notion while CDP or automation flags are active frequently triggers *"This browser or app may not be secure"* errors or Device Bound Session Credentials (DBSC) checks. Meanwhile, disposable `--isolated` browser sessions forget your login after every run, forcing endless 2FA and Passkey prompts.

---

## How Handoff's Isolated Window Solves This

Handoff splits **human login** and **AI automation** into two clean phases on the same dedicated profile:

```text
[1. You Log In (Pure Browser)]     [2. Isolated Local Profile]     [3. Agent Drives (Localhost CDP/MCP)]
handoff login work           --->  data/profiles/<id>/       --->  handoff up work --cdp / handoff mcp-server
Zero CDP flags during login        Zero main-browser overlap       127.0.0.1 only · Works with any MCP client
```

### Zero CDP Flags During Sign-In

When you run `handoff login` (or use **Official Sign-In** in the desktop app), Handoff launches Edge or Chrome **without** `--remote-debugging-port`. To the website, it is a 100% normal browser window—so Passkeys, phone prompts, and strict anti-bot checks work smoothly.

### Persistent Sessions, Zero Main-Browser Overlap

Once you sign in, your cookies and session state stay inside that account's own folder (`data/profiles/<account_id>/`). Your daily browser profile is never touched, and Handoff never extracts or injects cookies across browsers.

### On-Demand Localhost Debugging

Only when you explicitly launch with `--cdp` or call an MCP tool does Handoff attach a local debugging port bound strictly to `127.0.0.1` (ports `19222–19322`). Nothing is exposed to your LAN or the internet.

---

## Hot vs. Cold Profiles & Memory Optimization

Managing many accounts does not have to drain your RAM:

- **Hot profiles (`hot`)**: Accounts you keep active frequently. Handoff manages a configurable hot-window limit and helps reclaim idle memory.
- **Cold profiles (`cold`)**: Secondary or occasional accounts that stay stopped on disk until you or your AI agent opens them, then close cleanly via `handoff down <account>` or `stop_account`.
- **Automatic cleanup**: AI-launched windows and background tabs are optimized to release memory quickly when idle or minimized to the system tray.

## Related Guides

- [Accounts & Local Cloning](/en/guide/accounts-and-clone) — Two ways to create an isolated window
- [Security & Cloud Sync](/en/guide/security-and-sync) — How local credentials and backups are protected
- [Security Model](/en/reference/security-model) — Full technical security guarantees
