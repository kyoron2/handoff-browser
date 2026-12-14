# CLI Reference

Handoff exposes the `handoff` command (with `ghub` available as a short alias).

Every `<target>` argument accepts an **account ID**, **display label** (case-insensitive), **email address**, or **unique prefix**.

---

## Account Lifecycle

### `handoff ls`

List all isolated browser profiles, their live running state, active CDP port, and redacted proxy.

```bash
handoff ls
handoff ls --json
```

| Flag | Description |
| :--- | :--- |
| `--json` | Output account list as formatted JSON |

### `handoff login`

Add a new account using pure official sign-in (zero CDP flags during login).

```bash
handoff login [label] [--browser edge|chrome] [--proxy URL|direct] [--tier hot|cold]
```

| Argument / Flag | Description |
| :--- | :--- |
| `label` | Optional friendly display label (e.g. `work`) |
| `--browser` | Browser engine: `edge` or `chrome` |
| `--proxy` | Dedicated proxy URL (HTTP/SOCKS5) or `direct` |
| `--tier` | Profile tier: `hot` or `cold` |

### `handoff up`

Launch (or reuse) an account's isolated browser window.

```bash
handoff up <target> [--cdp] [--app]
```

| Flag | Description |
| :--- | :--- |
| `--cdp` | Enable localhost-only (`127.0.0.1`) CDP remote debugging |
| `--app` | Launch in distraction-free App mode |

### `handoff down`

Cleanly close a running isolated browser window.

```bash
handoff down <target>
```

---

## Local Profile Import

### `handoff import`

Scan local Microsoft Edge / Google Chrome profiles or non-destructively clone one into an isolated Handoff window (automatically skipping `Login Data*`, `Web Data*`, `Account Web Data*`, and browser caches).

```bash
# Scan local Edge and Chrome profiles
handoff import --scan
handoff import --scan --json

# Clone a specific profile
handoff import --browser edge --profile "Profile 1" --label work --tier hot --proxy http://127.0.0.1:7890
```

| Flag | Description |
| :--- | :--- |
| `--scan` | Scan and list local Edge/Chrome profiles |
| `--json` | Output scan results as JSON |
| `--browser` | Source browser: `edge` or `chrome` |
| `--profile` | Source profile folder name (e.g. `Default`, `Profile 1`) |
| `--label` | Optional friendly alias for the cloned profile |
| `--email` | Optional email override |
| `--tier` | Profile tier: `hot` or `cold` (default: `cold`) |
| `--proxy` | Custom proxy URL or `direct` |

---

## AI Agent, MCP & CDP

### `handoff mcp-server`

Start the unified stdio MCP JSON-RPC 2.0 server for all accounts (8 core tools + stateless multi-account `browser_*(account="...")` Playwright routing).

```bash
handoff mcp-server
```

### `handoff cdp`

Ensure an account is running with localhost CDP enabled and print its endpoint.

```bash
handoff cdp <target>        # http://127.0.0.1:<port>
handoff cdp <target> --ws   # ws://127.0.0.1:<port>/devtools/browser/...
```

### `handoff mcp`

Print a ready-to-paste single-account MCP or Playwright snippet.

```bash
handoff mcp <target> --client playwright-mcp
handoff mcp <target> --client chrome-devtools-mcp
handoff mcp <target> --client claude-code
handoff mcp <target> --client playwright-py
handoff mcp <target> --client all
```

---

## Proxy Rules (Optional)

### `handoff proxy flclash`

Generate a FlClash / Mihomo fixed-node override script or YAML routing rules.

```bash
handoff proxy flclash --format js
handoff proxy flclash --format yaml
```

---

## Windows OAuth Link Router

### `handoff router`

Manage the Windows `HKCU` OAuth default-browser link router, URL match patterns, and fallback browser.

```bash
handoff router --status [--json]
handoff router --register [--open-settings] [--json]
handoff router --unregister [--json]
handoff router --test [--json]
handoff router --add <pattern...> [--fallback edge|chrome] [--json]
handoff router --remove <pattern...> [--json]
handoff router --set <pattern...> [--json]
handoff router --reset-patterns [--json]
handoff router --fallback edge|chrome [--json]
```

---

## Desktop UI

### `handoff ui`

Launch the local Handoff desktop dashboard and system tray.

```bash
handoff ui [--port 18420] [--no-browser] [--no-tray]
```

| Flag | Default | Description |
| :--- | :---: | :--- |
| `--port` | `18420` | Localhost port for the UI server |
| `--no-browser` | `false` | Do not auto-open a browser tab |
| `--no-tray` | `false` | Run in foreground without system tray |
