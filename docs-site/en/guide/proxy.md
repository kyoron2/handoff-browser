# Proxy Configuration

Handoff supports standard **HTTP** and **SOCKS5** proxies out of the box—globally or per account—so each isolated window can use its own exit IP without affecting your system-wide traffic.

## Proxy Priority Order

When launching an isolated window, Handoff resolves the proxy in this order:

1. **Account-specific proxy** (set on the account card or via `--proxy` in CLI)
2. **Global default proxy** (configured in **Settings → Network / Proxy**)
3. **Direct connection** (no proxy flags passed to the browser)

---

## Supported Proxy Formats

You can configure any standard proxy URL:

- **HTTP / HTTPS proxy**: `http://127.0.0.1:7890` or `http://user:pass@proxy.example.com:8080`
- **SOCKS5 proxy**: `socks5://127.0.0.1:1080` or `socks5://user:pass@proxy.example.com:1080`
- **Explicit direct connection**: `direct` (bypasses any global default proxy for this specific account)

### Setting a Proxy via CLI

During sign-in or local cloning:

```bash
# Use a dedicated SOCKS5 proxy for this account
handoff login creator-us --proxy socks5://127.0.0.1:1080

# Force direct connection even if a global default proxy is set
handoff login local-dev --proxy direct

# Assign a proxy while cloning a local profile
handoff import --browser edge --profile "Profile 1" --label work --proxy http://127.0.0.1:7890
```

### Setting a Proxy in the Desktop App

1. Click any account card to open the **Edit Account** modal.
2. Enter the proxy URL in the **Proxy** field (or type `direct` to bypass the global proxy).
3. Click **Save**. The new proxy takes effect the next time that isolated window starts.

You can also test a proxy's live exit IP directly from the desktop app before opening your account.

---

## Automatic Credential Redaction

If your proxy URL contains authentication credentials (such as `http://alice:s3cr3t@proxy.example.com:8080`), Handoff automatically masks the username and password as `***@` everywhere user-facing or AI-facing:

- CLI listings (`handoff ls`, `handoff login`, `handoff up`) display `http://***@proxy.example.com:8080`.
- MCP responses (`list_accounts`, `open_account`) always redact credentials before returning data to an AI agent.

Your proxy password is never leaked into terminal logs or LLM context windows.

---

## Need Per-Account Fixed Nodes with FlClash / Mihomo?

If you use FlClash or Mihomo (Clash Meta) and want to pin different accounts to different country nodes automatically, check out the optional [FlClash / Mihomo Advanced Preset](/en/guide/proxy-flclash).
